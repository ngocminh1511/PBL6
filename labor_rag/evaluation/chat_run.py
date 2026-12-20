"""Run benchmark questions through the full chat pipeline and report latency, LLM tokens/cost and errors.

Needs no PostgreSQL or Redis (the pipeline is stateless); it does call Qdrant, Neo4j, the embedding
backend and the LLM, so every question costs LLM tokens. Start small:

    python -m labor_rag.evaluation.chat_run --limit 5
    python -m labor_rag.evaluation.chat_run --sample 30 --workers 3 --price-in 0.30 --price-out 2.50
    python -m labor_rag.evaluation.chat_run --category tien_luong --workers 2
    python -m labor_rag.evaluation.chat_run --out data/interim/chat_runs/my_run   # re-run: skips finished ids

Prices are USD per 1M tokens and are yours to pass (the provider's current price list); without them
tokens are reported but cost is not. Results are appended to <out>/results.jsonl as they finish, so a
crash or Ctrl+C loses nothing, and summary.json holds the aggregate. `data/` is git-ignored.
"""
from __future__ import annotations

import argparse
import json
import math
import queue
import random
import re
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from labor_rag.config import INTERIM_DIR

QUESTIONS = Path(__file__).with_name("benchmark_questions_v3.jsonl")
_WORD_RE = re.compile(r"\w{2,}", re.UNICODE)
_STOPWORDS = {
    "là", "gì", "nào", "như", "thế", "có", "những", "các", "của", "và", "trong", "cho",
    "được", "phải", "khi", "về", "tại", "với", "theo", "để", "hay", "không", "ra", "sao",
    "ai", "ở", "đâu", "bao", "nhiêu", "làm", "thì", "mà", "nếu", "vào", "từ", "đến",
}


def _content_tokens(text: str) -> set[str]:
    return {w for w in _WORD_RE.findall((text or "").lower()) if w not in _STOPWORDS and not w.isdigit()}


def _cosine(a, b) -> float:
    dot = sum(float(x) * float(y) for x, y in zip(a, b))
    na = math.sqrt(sum(float(x) * float(x) for x in a))
    nb = math.sqrt(sum(float(y) * float(y) for y in b))
    return dot / (na * nb) if na > 0 and nb > 0 else 0.0


def _extract_gold_articles(row: dict, evidences: list | None = None) -> tuple[set[tuple[str, str]], set[tuple[str, str]]]:
    """Return (all_gold_pairs, core_gold_pairs) of (document_id, dieu) from chunk_relevance and mapc."""
    all_gold: set[tuple[str, str]] = set()
    core_gold: set[tuple[str, str]] = set()
    for chunk_id, grade in (row.get("chunk_relevance") or {}).items():
        m = re.match(r"^([^:]+):d(\d+[a-zđ]?)(?::p\d+)?$", chunk_id)
        if m:
            pair = (m.group(1), m.group(2))
            all_gold.add(pair)
            if grade >= 2:
                core_gold.add(pair)
    rel = row.get("relevance") or {}
    for e in evidences or []:
        mapc = getattr(e, "mapc", None)
        doc_id = getattr(e, "document_id", None)
        dieu = getattr(e, "meta_dieu", None)
        if mapc in rel and doc_id and dieu:
            pair = (doc_id, str(dieu))
            all_gold.add(pair)
            if rel[mapc] >= 2:
                core_gold.add(pair)
    return all_gold, (core_gold or all_gold)


def _extract_cited_articles(answer: str, evidences: list) -> set[tuple[str | None, str]]:
    """Extract cited (document_id, dieu) pairs from answer text, resolving bare 'Điều N' against context."""
    from labor_rag.generation.citation_verify import CITE_RE, SO_HIEU_RE, SO_HIEU_WINDOW
    from labor_rag.ingest.chunk_schema import make_document_id

    all_ev = list(evidences) + [a for e in evidences for a in getattr(e, "amendments", [])]
    by_dieu: dict[str, set[str]] = {}
    for e in all_ev:
        dieu = getattr(e, "meta_dieu", None)
        doc_id = getattr(e, "document_id", None)
        if dieu and doc_id:
            by_dieu.setdefault(str(dieu), set()).add(doc_id)

    cited: set[tuple[str | None, str]] = set()
    for match in CITE_RE.finditer(answer or ""):
        dieu = match.group(1)
        tail = answer[match.end() : match.end() + SO_HIEU_WINDOW].split("Điều", 1)[0]
        so_hieu = SO_HIEU_RE.search(tail)
        if so_hieu:
            cited.add((make_document_id(so_hieu.group(0)), dieu))
        elif dieu in by_dieu:
            for doc_id in by_dieu[dieu]:
                cited.add((doc_id, dieu))
        else:
            cited.add((None, dieu))
    return cited


_RAGAS_SYSTEM = (
    "Bạn là bộ đánh giá RAGAS (Retrieval Augmented Generation Assessment) nghiêm ngặt cho hệ thống hỏi đáp pháp luật Việt Nam.\n"
    "Bạn chỉ được cung cấp CÂU TRẢ LỜI (ANSWER) và NGỮ CẢNH TRUY XUẤT (CONTEXT) (không biết câu hỏi gốc để tránh rò rỉ thông tin).\n"
    "Thực hiện 2 nhiệm vụ độc lập sau:\n"
    "1. Reverse Question Generation (cho Answer Relevancy - CHỈ dựa vào ANSWER, bỏ qua CONTEXT):\n"
    "   - Sinh đúng 3 câu hỏi tiếng Việt tự nhiên của người dùng mà nội dung thực chất đã giải đáp được trong ANSWER trả lời trực tiếp.\n"
    "   - KHÔNG đưa số hiệu điều luật/văn bản cụ thể vào câu hỏi sinh ra trừ khi toàn bộ câu trả lời chỉ giải thích riêng điều luật đó.\n"
    "   - Nếu ANSWER có phần nói rằng chưa tìm thấy quy định / thiếu dữ liệu cho một ý nào đó, tuyệt đối KHÔNG đưa ý bị thiếu đó vào 3 câu hỏi sinh ra.\n"
    "   - Đặt `noncommittal`: true nếu toàn bộ ANSWER từ chối trả lời hoặc hoàn toàn không tìm thấy quy định nào; ngược lại là false.\n"
    "2. Atomic Statement Extraction & Strict NLI Verification (cho Faithfulness = |V| / |S|):\n"
    "   - Tách toàn bộ ANSWER thành danh sách đầy đủ các mệnh đề đơn lẻ (atomic statements). Mỗi quy định, điều kiện, con số, "
    "căn cứ trích dẫn `[Điều X ...]` / `Phụ lục ...` VÀ mỗi câu thông báo giới hạn dữ liệu/chưa tìm thấy quy định đều phải tách thành mệnh đề riêng.\n"
    "   - Đối chiếu nghiêm ngặt từng mệnh đề với CONTEXT:\n"
    "     + `verdict`: 1 CHỈ KHI toàn bộ nội dung mệnh đề (con số, điều kiện, chủ thể) VÀ điều luật/phụ lục được viện dẫn trong mệnh đề đều có nội dung tường minh trong CONTEXT.\n"
    "     + `verdict`: 0 nếu mệnh đề: (a) viện dẫn Điều/Khoản/Phụ lục/Văn bản không có nội dung trong CONTEXT hoặc thuộc danh sách trích dẫn chưa xác minh, "
    "(b) suy diễn/thêm chi tiết ngoài CONTEXT, hoặc (c) là câu tuyên bố chưa tìm thấy quy định / thiếu dữ liệu / thiếu nội dung chi tiết.\n"
    "Trả về CHỈ MỘT JSON object hợp lệ theo mẫu:\n"
    '{"noncommittal": false, "generated_questions": ["câu hỏi 1?", "câu hỏi 2?", "câu hỏi 3?"], '
    '"statements": [{"statement": "...", "reason": "lý do ngắn gọn", "verdict": 1}]}'
)

_DISCLAIMER_RE = re.compile(
    r"chưa tìm thấy quy định|không tìm thấy quy định|ngoài phạm vi dữ liệu|"
    r"chưa có trong (?:cơ sở )?dữ liệu|không có nội dung chi tiết|chưa đủ căn cứ|"
    r"không đủ căn cứ|thiếu nguồn phụ lục|không bao gồm nội dung chi tiết",
    re.IGNORECASE,
)


_SO_HIEU_RE = re.compile(r"\d+/\d{4}/[\wĐđ-]+")


def _is_stmt_unverified(stmt_text: str, unverified_list: list[str]) -> bool:
    for u in unverified_list:
        m_dieu = re.search(r"Điều\s+\d+[a-zđ]?", u, re.IGNORECASE)
        m_pl = re.search(r"Phụ\s*lục\s+(?:\d+[ab]?|[IVXLCDM]+[ab]?)", u, re.IGNORECASE)
        head = m_dieu.group(0) if m_dieu else (m_pl.group(0) if m_pl else u)
        if head.lower() in stmt_text.lower():
            m_sh = _SO_HIEU_RE.search(u)
            if not m_sh or m_sh.group(0).lower() in stmt_text.lower():
                return True
    return False


def compute_ragas_scores(question: str, answer: str, ev_texts: list[str], embedder=None, check: dict | None = None) -> dict:
    """Compute strict RAGAS Faithfulness = |V|/|S| (zero question leakage) and Answer Relevancy = (1/N) * sum cos(e_q, e_qi)."""
    check = check or {}
    unverified_list = list(check.get("unverified") or [])
    context_str = "\n\n---\n\n".join(ev_texts) if ev_texts else ""
    parsed = None
    if embedder is not None and answer.strip() and context_str.strip():
        from labor_rag.generation.llm_client import complete
        unverified_note = (
            f"\n\nDANH SÁCH TRÍCH DẪN CHƯA XÁC MINH (KHÔNG CÓ TRONG CONTEXT): {', '.join(unverified_list)}"
            if unverified_list else ""
        )
        user_prompt = (
            f"CÂU TRẢ LỜI (ANSWER):\n{answer}\n\n"
            f"NGỮ CẢNH TRUY XUẤT (CONTEXT):\n{context_str[:14000]}"
            f"{unverified_note}\n\n"
            "Hãy trả về JSON đánh giá RAGAS nghiêm ngặt."
        )
        try:
            raw = complete(_RAGAS_SYSTEM, user_prompt, max_tokens=2500)
            m = re.search(r"\{.*\}", raw, re.DOTALL)
            if m:
                parsed = json.loads(m.group(0))
        except Exception:
            parsed = None

    if parsed and isinstance(parsed.get("statements"), list) and parsed["statements"]:
        ragas_method = "llm"
        stmts = [s for s in parsed["statements"] if isinstance(s, dict)]
        supported_v = 0
        penalized_unverified = set()
        for s in stmts:
            st_text = str(s.get("statement") or "")
            v = 1 if int(bool(s.get("verdict", 0))) == 1 else 0
            if _DISCLAIMER_RE.search(st_text):
                v = 0
            if _is_stmt_unverified(st_text, unverified_list):
                v = 0
                for u in unverified_list:
                    if _is_stmt_unverified(st_text, [u]):
                        penalized_unverified.add(u)
            supported_v += v
        total_s = len(stmts)
        # Ensure every unverified citation detected by verify_citations counts against faithfulness
        unverified_target = max(len(set(unverified_list)), int(check.get("unverified_count") or 0))
        missing_unverified = max(0, unverified_target - len(penalized_unverified))
        if missing_unverified > 0:
            total_s += missing_unverified
        faithfulness = round(supported_v / total_s, 4) if total_s > 0 else 0.0
    else:
        ragas_method = "fallback"
        # Fallback NLI statement check when running offline unit tests without LLM/embedder
        sents = [s.strip() for s in re.split(r"[\n.!?]+", answer) if len(s.strip()) >= 15]
        ev_tokens = _content_tokens(context_str)
        total_s = len(sents)
        if total_s and ev_tokens:
            supported_v = sum(
                1 for s in sents
                if not _DISCLAIMER_RE.search(s)
                and not _is_stmt_unverified(s, unverified_list)
                and (lambda st: len(st & ev_tokens) / len(st) >= 0.5 if st else True)(_content_tokens(s))
            )
            faithfulness = round(supported_v / total_s, 4)
        else:
            supported_v = total_s if check.get("all_verified", True) else 0
            faithfulness = 1.0 if check.get("all_verified", True) else 0.0

    gen_qs = [q.strip() for q in (parsed.get("generated_questions") or []) if isinstance(q, str) and q.strip()][:3] if parsed else []
    noncommittal = bool(parsed.get("noncommittal", False)) if parsed else (
        bool(_DISCLAIMER_RE.search(answer)) and len(answer.strip()) < 250
    )
    if noncommittal or not answer.strip():
        answer_relevancy = 0.0
    elif embedder is not None and gen_qs and question.strip():
        try:
            vecs = embedder.encode([question] + gen_qs)
            q_vec, g_vecs = vecs[0], vecs[1:]
            sims = [_cosine(q_vec, gv) for gv in g_vecs]
            answer_relevancy = round(max(0.0, statistics.fmean(sims)), 4)
        except Exception:
            q_tokens, a_tokens = _content_tokens(question), _content_tokens(answer)
            answer_relevancy = round(len(q_tokens & a_tokens) / len(q_tokens), 4) if q_tokens else 0.0
    else:
        q_tokens, a_tokens = _content_tokens(question), _content_tokens(answer)
        answer_relevancy = round(len(q_tokens & a_tokens) / len(q_tokens), 4) if q_tokens else (1.0 if answer.strip() else 0.0)

    return {
        "faithfulness": faithfulness,
        "answer_relevancy": answer_relevancy,
        "ragas_statements_supported": supported_v,
        "ragas_statements_total": total_s,
        "ragas_method": ragas_method,
    }


def compute_generation_metrics(row: dict, result: dict, embedder=None) -> dict:
    """Compute RAGAS Faithfulness, RAGAS Answer Relevancy, Citation Precision, and Citation Recall."""
    question = row.get("question") or ""
    answer = result.get("answer") or ""
    evidences = result.get("evidence") or []
    check = result.get("citation_check") or {}

    # 1. Citation Precision & Recall (against benchmark Ground Truth chunk_relevance)
    all_gold, core_gold = _extract_gold_articles(row, evidences)
    cited = _extract_cited_articles(answer, evidences)
    if all_gold:
        cited_gold = cited & all_gold
        cited_core = cited & core_gold
        citation_precision = round(len(cited_gold) / len(cited), 4) if cited else 0.0
        citation_recall = round(len(cited_gold) / len(all_gold), 4)
        core_citation_recall = round(len(cited_core) / len(core_gold), 4) if core_gold else citation_recall
    else:
        citation_precision = None
        citation_recall = None
        core_citation_recall = None

    # 2. Official RAGAS Faithfulness (|V|/|S|) & Answer Relevancy (mean cos(e_q, e_qi))
    ev_texts = []
    for e in evidences:
        if getattr(e, "text", ""):
            block = [f"[{getattr(e, 'citation', '')}] {getattr(e, 'ten', '')}", getattr(e, "text", "")]
            for am in getattr(e, "amendments", None) or []:
                if getattr(am, "text", ""):
                    block.append(f"Được sửa đổi bởi [{getattr(am, 'citation', '')}]:\n{getattr(am, 'text', '')}")
            ev_texts.append("\n".join(block))
    ragas = compute_ragas_scores(question, answer, ev_texts, embedder=embedder, check=check)

    return {
        "faithfulness": ragas["faithfulness"],
        "answer_relevancy": ragas["answer_relevancy"],
        "ragas_statements_supported": ragas["ragas_statements_supported"],
        "ragas_statements_total": ragas["ragas_statements_total"],
        "ragas_method": ragas["ragas_method"],
        "citation_precision": citation_precision,
        "citation_recall": citation_recall,
        "core_citation_recall": core_citation_recall,
    }


def load_questions(path: Path, *, ids=None, category=None, sample=None, limit=None, seed=0) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if ids:
        rows = [r for r in rows if r["id"] in set(ids)]
    if category:
        rows = [r for r in rows if r.get("category") == category]
    if sample and sample < len(rows):
        rows = random.Random(seed).sample(rows, sample)
    return rows[:limit] if limit else rows


def run_one(pipeline, row: dict, *, top_k=8, rerank_top_n=5) -> dict:
    """Ask one question; never raises, a failure becomes a row with ok=False and the failing stage."""
    from labor_rag.generation.llm_client import record_usage
    from labor_rag.services.chat import PipelineError

    out = {"id": row["id"], "category": row.get("category"), "question": row["question"], "ok": False}
    started = time.perf_counter()
    result = None
    with record_usage() as calls:
        try:
            result = pipeline.ask(row["question"], top_k=top_k, rerank_top_n=rerank_top_n)
        except PipelineError as exc:
            out.update(error_stage=exc.stage, error_type=exc.error_type)
        except Exception as exc:  # setup problems, e.g. an unreachable database
            out.update(error_stage="setup", error_type=type(exc).__name__, error=str(exc)[:300])
    out["wall_ms"] = round((time.perf_counter() - started) * 1000)
    if result is not None:
        gold = set((row.get("relevance") or {}))
        check = result["citation_check"]
        embedder = getattr(getattr(pipeline, "retriever", None), "model", None)
        gen_metrics = compute_generation_metrics(row, result, embedder=embedder)
        out.update(
            ok=True, pipeline_ms=result["execution_time_ms"],
            timings_ms=result["pipeline_trace"]["timings_ms"],
            evidence=len(result["evidence"]), answer_chars=len(result["answer"]),
            answer=result["answer"],
            citations_verified=bool(check["all_verified"]), unverified=len(check["unverified"]),
            warnings=result["warnings"],
            # Reference only: the benchmark's gold Dieu among the evidence handed to the LLM.
            gold_in_context=bool(gold & {e.mapc for e in result["evidence"] if e.mapc}) if gold else None,
            **gen_metrics,
        )
    out["llm_calls"] = len([c for c in calls if "error_type" not in c])
    out["prompt_tokens"] = sum(c.get("prompt_tokens") or 0 for c in calls)
    out["completion_tokens"] = sum(c.get("completion_tokens") or 0 for c in calls)
    out["llm_seconds"] = round(sum(c["seconds"] for c in calls), 2)
    failed = [c for c in calls if "error_type" in c]
    if failed:  # the LLM provider's own error, which the pipeline error deliberately hides
        out["llm_error"] = {"type": failed[-1]["error_type"], "message": failed[-1]["error"]}
    return out


def percentile(values, q):
    values = sorted(values)
    return values[min(len(values) - 1, round(q * (len(values) - 1)))] if values else None


def summarize(rows: list[dict], *, price_in=None, price_out=None, total_questions=None) -> dict:
    ok = [r for r in rows if r["ok"]]
    walls = [r.get("pipeline_ms") if r.get("pipeline_ms") is not None else r["wall_ms"] for r in ok]
    tokens_in = sum(r["prompt_tokens"] for r in rows)
    tokens_out = sum(r["completion_tokens"] for r in rows)
    stages = {}
    for r in ok:
        for stage, ms in r["timings_ms"].items():
            stages.setdefault(stage, []).append(ms)
    errors = {}
    for r in rows:
        if not r["ok"]:
            key = f"{r['error_stage']}: {r['error_type']}"
            if r.get("llm_error"):
                key += f" ({r['llm_error']['type']}: {r['llm_error']['message'][:80]})"
            errors.setdefault(key, []).append(r["id"])
    def _mean_metric(key: str):
        vals = [r[key] for r in ok if r.get(key) is not None]
        return round(statistics.fmean(vals), 4) if vals else None

    gen_summary = {
        k: _mean_metric(k)
        for k in ("faithfulness", "answer_relevancy", "citation_precision", "citation_recall", "core_citation_recall")
    }
    summary = {
        "questions": len(rows), "ok": len(ok), "failed": len(rows) - len(ok),
        "latency_ms": {"mean": round(statistics.fmean(walls)) if walls else None, "p50": percentile(walls, .5),
                       "p90": percentile(walls, .9), "p95": percentile(walls, .95), "max": max(walls, default=None)},
        "stage_mean_ms": {s: round(statistics.fmean(v)) for s, v in stages.items()},
        "llm": {"calls": sum(r["llm_calls"] for r in rows), "prompt_tokens": tokens_in,
                "completion_tokens": tokens_out,
                "tokens_per_question": round((tokens_in + tokens_out) / len(rows)) if rows else None,
                "llm_seconds_mean": round(statistics.fmean(r["llm_seconds"] for r in rows), 2) if rows else None},
        "generation_metrics": gen_summary,
        "errors": errors,
        "citations_all_verified": sum(r["citations_verified"] for r in ok),
        "gold_in_context": {"hit": sum(bool(r["gold_in_context"]) for r in ok),
                            "of": sum(r["gold_in_context"] is not None for r in ok)},
    }
    if price_in is not None and price_out is not None and rows:
        cost = tokens_in / 1e6 * price_in + tokens_out / 1e6 * price_out
        summary["cost_usd"] = {"total": round(cost, 4), "per_question": round(cost / len(rows), 5)}
        if total_questions:
            summary["cost_usd"]["projected_for_all"] = round(cost / len(rows) * total_questions, 2)
    return summary


def format_summary(s: dict, wall_seconds: float | None = None) -> str:
    lat, llm = s["latency_ms"], s["llm"]
    lines = [f"Câu hỏi: {s['questions']}  thành công: {s['ok']}  lỗi: {s['failed']}"]
    if wall_seconds:
        lines.append(f"Tổng thời gian chạy: {wall_seconds:.0f}s ({s['questions'] / wall_seconds * 60:.1f} câu/phút)")
    lines.append(f"Độ trễ mỗi câu (ms): mean {lat['mean']}  p50 {lat['p50']}  p90 {lat['p90']}  p95 {lat['p95']}  max {lat['max']}")
    lines.append("Trung bình theo bước (ms): " + ", ".join(f"{k} {v}" for k, v in s["stage_mean_ms"].items()))
    lines.append(f"LLM: {llm['calls']} lần gọi, {llm['prompt_tokens']} token vào + {llm['completion_tokens']} token ra "
                 f"(~{llm['tokens_per_question']} token/câu, {llm['llm_seconds_mean']}s LLM/câu)")
    if "cost_usd" in s:
        c = s["cost_usd"]
        lines.append(f"Chi phí: ${c['total']} tổng, ${c['per_question']}/câu"
                     + (f", ước tính cả bộ ${c['projected_for_all']}" if "projected_for_all" in c else ""))
    else:
        lines.append("Chi phí: chưa tính (truyền --price-in và --price-out, USD / 1 triệu token)")
    gold = s["gold_in_context"]
    lines.append(f"Trích dẫn xác minh đủ: {s['citations_all_verified']}/{s['ok']}  ·  Điều gold nằm trong ngữ cảnh: {gold['hit']}/{gold['of']}")
    gm = s.get("generation_metrics") or {}
    if any(v is not None for v in gm.values()):
        lines.append(
            f"Chất lượng sinh (mean): Faithfulness {gm.get('faithfulness')}  ·  "
            f"Answer Relevancy {gm.get('answer_relevancy')}  ·  "
            f"Citation Precision {gm.get('citation_precision')}  ·  "
            f"Citation Recall {gm.get('citation_recall')} (Core {gm.get('core_citation_recall')})"
        )
    for error, ids in s["errors"].items():
        lines.append(f"LỖI {len(ids)} câu - {error}: {', '.join(ids[:8])}{' …' if len(ids) > 8 else ''}")
    return "\n".join(lines)


class SharedEmbedder:
    """One embedding model for every worker: it is the large object, and encode() runs under a lock."""

    def __init__(self, inner):
        self.inner, self.lock = inner, threading.Lock()

    def encode(self, *args, **kwargs):
        with self.lock:
            return self.inner.encode(*args, **kwargs)


def build_pipelines(settings, workers: int) -> list:
    from labor_rag.appendices.runtime import AppendixCatalog
    from labor_rag.retrieval.hybrid_retrieve import HybridRetriever
    from labor_rag.services.chat import ChatPipeline
    from labor_rag.services.embedding import EmbeddingProvider

    model = SharedEmbedder(EmbeddingProvider(settings, backend=settings.query_backend))
    model.encode("khởi động")  # load the weights once, so no question's latency includes it
    catalog = AppendixCatalog()
    # A retriever keeps per-request state (graph_warning), so each worker gets its own.
    return [ChatPipeline(HybridRetriever(settings=settings, model=model), catalog, settings) for _ in range(workers)]


def run_all(pipelines, rows, out_file: Path, *, top_k=8, rerank_top_n=5) -> list[dict]:
    free = queue.Queue()
    for pipeline in pipelines:
        free.put(pipeline)
    write_lock = threading.Lock()
    done = []

    def task(row):
        pipeline = free.get()
        try:
            result = run_one(pipeline, row, top_k=top_k, rerank_top_n=rerank_top_n)
        finally:
            free.put(pipeline)
        with write_lock:
            with out_file.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(result, ensure_ascii=False) + "\n")
            done.append(result)
            status = "ok " if result["ok"] else "ERR"
            print(f"[{len(done)}/{len(rows)}] {status} {result['id']} {result['wall_ms']}ms "
                  f"{result['prompt_tokens'] + result['completion_tokens']} tok"
                  + ("" if result["ok"] else f"  {result['error_stage']}: {result['error_type']}"), flush=True)
        return result

    with ThreadPoolExecutor(max_workers=len(pipelines)) as pool:
        list(pool.map(task, rows))
    return done


def main(argv=None) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--questions", type=Path, default=QUESTIONS)
    parser.add_argument("--ids", help="comma-separated question ids, e.g. q01,q07")
    parser.add_argument("--category")
    parser.add_argument("--sample", type=int, help="random subset of this size (see --seed)")
    parser.add_argument("--limit", type=int, help="only the first N questions")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--workers", type=int, default=1, help="parallel questions; keep 1 on a free LLM tier")
    parser.add_argument("--top-k", type=int, default=8)
    parser.add_argument("--rerank-top-n", type=int, default=5)
    parser.add_argument("--price-in", type=float, help="USD per 1M prompt tokens")
    parser.add_argument("--price-out", type=float, help="USD per 1M completion tokens")
    parser.add_argument("--out", type=Path, help="run directory; an existing one is resumed")
    parser.add_argument("--recompute-ragas", action="store_true", help="recompute RAGAS metrics on existing answers in --out")
    args = parser.parse_args(argv)

    all_questions = load_questions(args.questions)
    total = len(all_questions)
    q_by_id = {r["id"]: r for r in all_questions}
    rows = load_questions(args.questions, ids=args.ids.split(",") if args.ids else None, category=args.category,
                          sample=args.sample, limit=args.limit, seed=args.seed)
    out_dir = args.out or INTERIM_DIR / "chat_runs" / datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)
    results_file = out_dir / "results.jsonl"
    existing = [json.loads(line) for line in results_file.read_text(encoding="utf-8").splitlines() if line.strip()] \
        if results_file.exists() else []
    kept = [r for r in existing if r.get("ok")]
    if len(kept) != len(existing):
        results_file.write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in kept),
            encoding="utf-8",
        )
    finished = {r["id"] for r in kept}
    todo = [r for r in rows if r["id"] not in finished]
    print(f"{len(rows)} câu được chọn, {len(finished & {r['id'] for r in rows})} đã thành công, chạy {len(todo)} câu → {out_dir}")

    started = time.perf_counter()
    if todo:
        from labor_rag.settings import Settings
        settings = Settings()
        print(f"LLM: {settings.LLM_PROVIDER}, embedding: {settings.query_backend}, workers: {min(args.workers, len(todo))}")
        run_all(build_pipelines(settings, min(args.workers, len(todo))), todo, results_file,
                top_k=args.top_k, rerank_top_n=args.rerank_top_n)
    elif args.recompute_ragas and kept:
        from copy import copy
        from labor_rag.appendices.runtime import AppendixCatalog
        from labor_rag.generation.citation_verify import verify_citations
        from labor_rag.generation.llm_client import use_settings
        from labor_rag.retrieval.hybrid_retrieve import HybridRetriever
        from labor_rag.services.embedding import EmbeddingProvider
        from labor_rag.settings import Settings

        settings = Settings()
        embedder = SharedEmbedder(EmbeddingProvider(settings, backend=settings.query_backend))
        embedder.encode("khởi động")
        catalog = AppendixCatalog()
        chosen_ids = {r["id"] for r in rows}
        target_rows = [r for r in kept if r["id"] in chosen_ids]
        num_workers = max(1, min(args.workers, len(target_rows)))
        retrievers = queue.Queue()
        for _ in range(num_workers):
            retrievers.put(HybridRetriever(settings=settings, model=embedder))
        write_lock = threading.Lock()
        done_count = [0]

        def recompute_one(r):
            if r.get("answer") and r["id"] in q_by_id:
                ret = retrievers.get()
                try:
                    with use_settings(settings):
                        evidences = ret.retrieve(r["question"], top_k=args.top_k)
                        evidences = copy(catalog).augment(r["question"], list(evidences), limit=6)
                        check = verify_citations(r["answer"], evidences)
                        check["unverified_count"] = r.get("unverified", 0)
                        prev_cp, prev_cr, prev_ccr = r.get("citation_precision"), r.get("citation_recall"), r.get("core_citation_recall")
                        gm = compute_generation_metrics(
                            q_by_id[r["id"]],
                            {"answer": r["answer"], "evidence": evidences, "citation_check": check},
                            embedder=embedder,
                        )
                        if prev_cp is not None:
                            gm["citation_precision"] = prev_cp
                            gm["citation_recall"] = prev_cr
                            gm["core_citation_recall"] = prev_ccr
                        r.update(gm)
                        r["wall_ms"] = r.get("pipeline_ms", r["wall_ms"])
                finally:
                    retrievers.put(ret)
                with write_lock:
                    done_count[0] += 1
                    idx = done_count[0]
                    print(
                        f"[{idx}/{len(target_rows)}] RAGAS {r['id']} -> Faithfulness={gm['faithfulness']} "
                        f"({gm['ragas_statements_supported']}/{gm['ragas_statements_total']}), "
                        f"AR={gm['answer_relevancy']}, CP={gm['citation_precision']}, CR={gm['citation_recall']}",
                        flush=True,
                    )
                    if idx % 10 == 0 or idx == len(target_rows):
                        results_file.write_text(
                            "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in kept),
                            encoding="utf-8",
                        )

        with ThreadPoolExecutor(max_workers=num_workers) as pool:
            list(pool.map(recompute_one, target_rows))
    wall = time.perf_counter() - started

    everything = [json.loads(line) for line in results_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    chosen = {r["id"] for r in rows}
    summary = summarize([r for r in everything if r["id"] in chosen], price_in=args.price_in,
                        price_out=args.price_out, total_questions=total)
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n" + format_summary(summary, wall if todo else None))


if __name__ == "__main__":
    main()

