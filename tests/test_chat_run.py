import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from labor_rag.evaluation import chat_run
from labor_rag.generation import llm_client
from labor_rag.services.chat import PipelineError


class FakePipeline:
    """Stands in for ChatPipeline: asks the (patched) LLM twice, like rerank + generation."""

    def __init__(self, fail_stage=None):
        self.fail_stage = fail_stage

    def ask(self, question, *, top_k, rerank_top_n):
        if self.fail_stage:
            try:
                llm_client.complete("s", "u")
            except Exception as exc:
                raise PipelineError(self.fail_stage, exc) from None
        llm_client.complete("s", "u")
        llm_client.complete("s", "u")
        return {"answer": "trả lời", "execution_time_ms": 120, "warnings": [],
                "evidence": [SimpleNamespace(mapc="20.5.LQ.6"), SimpleNamespace(mapc=None)],
                "citation_check": {"all_verified": True, "unverified": []},
                "pipeline_trace": {"timings_ms": {"retrieval": 40, "generation": 70}}}


def usage(prompt=100, completion=20):
    return lambda config, system, user, max_tokens: ("ok", {"model": "m", "prompt": prompt, "completion": completion})


def test_run_one_sums_tokens_and_calls_and_checks_gold():
    row = {"id": "q1", "category": "c", "question": "?", "relevance": {"20.5.LQ.6": 3}}
    with patch.object(llm_client, "_complete", usage()):
        result = chat_run.run_one(FakePipeline(), row)
    assert result["ok"] and result["llm_calls"] == 2
    assert (result["prompt_tokens"], result["completion_tokens"]) == (200, 40)
    assert result["gold_in_context"] is True and result["timings_ms"]["retrieval"] == 40


def test_failure_keeps_stage_and_the_hidden_llm_error():
    def boom(*args):
        raise RuntimeError("429 quota exceeded")
    with patch.object(llm_client, "_complete", boom):
        result = chat_run.run_one(FakePipeline(fail_stage="generation"), {"id": "q2", "question": "?"})
    assert not result["ok"] and result["error_stage"] == "generation"
    assert result["llm_error"] == {"type": "RuntimeError", "message": "429 quota exceeded"}
    assert result["llm_calls"] == 0


def test_recording_is_off_unless_requested():
    with patch.object(llm_client, "_complete", usage()):
        assert llm_client.complete("s", "u") == "ok"


def test_summary_costs_percentiles_and_error_groups():
    rows = [{"id": f"q{i}", "ok": True, "wall_ms": 1000 * (i + 1), "timings_ms": {"generation": 500},
             "prompt_tokens": 1_000_000, "completion_tokens": 100_000, "llm_calls": 2, "llm_seconds": 2.0,
             "citations_verified": True, "gold_in_context": i % 2 == 0} for i in range(4)]
    rows.append({"id": "q9", "ok": False, "error_stage": "rerank", "error_type": "ClientError", "wall_ms": 50,
                 "prompt_tokens": 0, "completion_tokens": 0, "llm_calls": 0, "llm_seconds": 0.0,
                 "llm_error": {"type": "ClientError", "message": "429"}})
    summary = chat_run.summarize(rows, price_in=0.5, price_out=2.0, total_questions=100)
    assert summary["ok"] == 4 and summary["failed"] == 1
    assert summary["latency_ms"]["max"] == 4000 and summary["latency_ms"]["p50"] in (2000, 3000)
    assert summary["cost_usd"] == {"total": 2.8, "per_question": 0.56, "projected_for_all": 56.0}
    assert summary["errors"] == {"rerank: ClientError (ClientError: 429)": ["q9"]}
    assert summary["gold_in_context"] == {"hit": 2, "of": 4}
    assert "cost_usd" not in chat_run.summarize(rows)
    assert "ước tính cả bộ" in chat_run.format_summary(summary)


def test_question_selection_is_reproducible():
    path = chat_run.QUESTIONS
    assert len(chat_run.load_questions(path, limit=3)) == 3
    assert [r["id"] for r in chat_run.load_questions(path, ids=["q01"])] == ["q01"]
    first = [r["id"] for r in chat_run.load_questions(path, sample=5, seed=1)]
    assert first == [r["id"] for r in chat_run.load_questions(path, sample=5, seed=1)]


def test_run_all_writes_every_result_as_it_finishes(tmp_path):
    rows = [{"id": f"q{i}", "question": "?"} for i in range(5)]
    target = tmp_path / "results.jsonl"
    with patch.object(llm_client, "_complete", usage()):
        done = chat_run.run_all([FakePipeline(), FakePipeline()], rows, target)
    written = [json.loads(line)["id"] for line in target.read_text(encoding="utf-8").splitlines()]
    assert sorted(written) == sorted(r["id"] for r in rows) and len(done) == 5


def test_generation_metrics_computation():
    row = {
        "id": "q01",
        "question": "Người lao động có những quyền cơ bản nào về an toàn, vệ sinh lao động?",
        "chunk_relevance": {
            "84-2015-qh13:d6:p1": 3,
            "84-2015-qh13:d23": 2,
            "84-2015-qh13:d70": 1,
        },
    }
    evidences = [
        SimpleNamespace(
            document_id="84-2015-qh13",
            meta_dieu="6",
            mapc="20.5.LQ.6",
            text="Người lao động có quyền được bảo đảm các điều kiện làm việc công bằng, an toàn, vệ sinh lao động.",
            amendments=[],
        ),
        SimpleNamespace(
            document_id="84-2015-qh13",
            meta_dieu="23",
            mapc="20.5.LQ.23",
            text="Người lao động làm việc có yếu tố nguy hiểm được cấp phương tiện bảo vệ cá nhân.",
            amendments=[],
        ),
    ]
    result = {
        "answer": (
            "Theo Điều 6 Luật 84/2015/QH13, người lao động có quyền được bảo đảm điều kiện làm việc an toàn, "
            "vệ sinh lao động. Ngoài ra theo Điều 23, người lao động được cấp phương tiện bảo vệ cá nhân."
        ),
        "evidence": evidences,
        "citation_check": {"verified": ["Điều 6 84/2015/QH13", "Điều 23"], "unverified": [], "all_verified": True},
    }
    m = chat_run.compute_generation_metrics(row, result)
    assert m["citation_precision"] == 1.0
    assert m["core_citation_recall"] == 1.0
    assert round(m["citation_recall"], 2) == 0.67
    assert m["faithfulness"] > 0.8
    assert m["answer_relevancy"] > 0.5


if __name__ == "__main__":
    import pathlib, tempfile, sys
    tests = [(name, fn) for name, fn in list(globals().items()) if name.startswith("test_") and callable(fn)]
    failed = 0
    for name, fn in tests:
        try:
            if "tmp_path" in fn.__code__.co_varnames[: fn.__code__.co_argcount]:
                with tempfile.TemporaryDirectory() as td:
                    fn(pathlib.Path(td))
            else:
                fn()
            print(f"PASS {name}")
        except Exception as e:
            failed += 1
            print(f"FAIL {name}: {type(e).__name__}: {e}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)

