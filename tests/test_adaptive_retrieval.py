"""Tests for adaptive chunk-capped retrieval, coupled graph scores, strict rerank, and cited-evidence filtering."""
from types import SimpleNamespace

from labor_rag.appendices.runtime import AppendixCatalog
from labor_rag.generation.citation_verify import filter_cited_evidence, verify_citations
from labor_rag.retrieval.hybrid_retrieve import Evidence, HybridRetriever, select_adaptive_hits
from labor_rag.retrieval.rerank import rerank
from labor_rag.services.chat import ChatPipeline
from labor_rag.settings import Settings


def make_point(chunk_id: str, score: float, doc_id: str = "45-2019-qh14", dieu: str = "25", de_muc: str = "Bộ luật số 45/2019/QH14"):
    return SimpleNamespace(
        score=score,
        payload={
            "chunk_id": chunk_id,
            "document_id": doc_id,
            "meta_dieu": dieu,
            "meta_de_muc": de_muc,
            "ten": f"Điều {dieu}",
            "text": f"Nội dung {chunk_id}",
        },
    )


def test_select_adaptive_hits_caps_chunks_and_prunes_only_clear_noise_tails():
    # top_score=0.78 -> floor=max(0.30, 0.78*0.55=0.429): keeps 0.55 secondary provision, prunes 0.34 noise
    hits = [
        make_point("45-2019-qh14:d25:p1", 0.78, dieu="25"),
        make_point("45-2019-qh14:d26", 0.72, dieu="26"),
        make_point("45-2019-qh14:d24", 0.55, dieu="24"),
        make_point("45-2019-qh14:d91", 0.34, dieu="91"),
    ]
    kept = select_adaptive_hits(hits, max_chunks=8)
    assert [h.payload["chunk_id"] for h in kept] == ["45-2019-qh14:d25:p1", "45-2019-qh14:d26", "45-2019-qh14:d24"]

    # Absolute min_score floor (0.30) still cuts noise when top_score is moderate (0.45 * 0.55 = 0.2475 < 0.30)
    moderate_hits = [
        make_point("d1", 0.45, dieu="1"),
        make_point("d2", 0.35, dieu="2"),
        make_point("d3", 0.25, dieu="3"),
    ]
    assert [h.payload["chunk_id"] for h in select_adaptive_hits(moderate_hits, max_chunks=8)] == ["d1", "d2"]

    # Hard cap at max_chunks even when all scores are high
    uniform = [make_point(f"45-2019-qh14:d{i}", 0.85 - i * 0.01, dieu=str(i)) for i in range(12)]
    assert len(select_adaptive_hits(uniform, max_chunks=8)) == 8


def test_vector_search_requests_max_top_k_chunks_not_overfetched_articles():
    seen_limits = []
    hits = [
        make_point("45-2019-qh14:d25:p1", 0.81, dieu="25"),
        make_point("45-2019-qh14:d25:p2", 0.79, dieu="25"),
        make_point("45-2019-qh14:d26", 0.76, dieu="26"),
        make_point("45-2019-qh14:d91", 0.34, dieu="91"),
    ]

    class FakeQdrant:
        def query_points(self, **kwargs):
            seen_limits.append(kwargs["limit"])
            return SimpleNamespace(points=hits[: kwargs["limit"]])

    retriever = object.__new__(HybridRetriever)
    retriever.model = SimpleNamespace(encode=lambda *a, **kw: SimpleNamespace(tolist=lambda: [0.1, 0.2]))
    retriever.qdrant = FakeQdrant()
    retriever.collection = "test"

    results = retriever.vector_search("thử việc", top_k=8)
    assert seen_limits == [8]
    # 2 chunks of d25 collapse into 1 Dieu, d91 (0.34) is pruned by score -> only 2 Dieu returned
    assert [e.meta_dieu for e in results] == ["25", "26"]
    assert results[0].score == 0.81


def test_graph_and_reference_expand_apply_coupled_decay_score():
    retriever = object.__new__(HybridRetriever)
    retriever.database = "neo4j"
    retriever.dataset_id = "lao_dong_v7"

    class FakeSession:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def run(self, query, **kwargs):
            if "REFERS_TO" in query:
                return [{"seed_mapc": "m1", "mapc": "m2", "ten": "Điều 2"}]
            return [{
                "index": 0, "hop": 1, "relation": "CITES_COMPONENT",
                "document_id": "145-2020-nd-cp", "article_number": "5",
                "clause_number": "1", "point_number": None, "text": "Khoản 1 Điều 5",
            }]

    retriever.neo4j = SimpleNamespace(session=lambda **kw: FakeSession())
    retriever.in_force_payloads = lambda doc_ids: [{
        "chunk_id": "145-2020-nd-cp:d5", "document_id": "145-2020-nd-cp",
        "meta_dieu": "5", "meta_de_muc": "Nghị định 145/2020/NĐ-CP", "ten": "Điều 5", "text": "Full",
    }]

    g_hits = retriever.graph_expand(["m1"], seed_scores={"m1": 0.8})
    assert len(g_hits) == 1 and g_hits[0].score == round(0.8 * 0.92, 4)

    seed = Evidence("45-2019-qh14:d25", "m1", "Điều 25", "Text", "vector", score=0.75, document_id="45-2019-qh14", meta_dieu="25")
    r_hits = retriever.reference_expand([seed])
    assert len(r_hits) == 1 and r_hits[0].score == round(0.75 * 0.92, 4)


def test_rerank_filters_even_when_candidates_at_or_below_top_n(monkeypatch):
    import labor_rag.retrieval.rerank as ranking

    candidates = [
        Evidence(f"45-2019-qh14:d{d}", None, f"Điều {d}", f"Text {d}", "vector", 0.8 - i * 0.05,
                 document_id="45-2019-qh14", meta_dieu=str(d))
        for i, d in enumerate([26, 25, 24, 91])
    ]
    calls = []
    monkeypatch.setattr(ranking, "complete", lambda *a, **kw: calls.append(True) or "[1, 0]")
    picked = rerank("thời gian thử việc", candidates, top_n=5)
    assert len(calls) == 1
    assert [e.meta_dieu for e in picked] == ["25", "26"]


def test_chat_pipeline_retains_only_evidence_used_in_final_answer(tmp_path, monkeypatch):
    import labor_rag.generation.answer as generation
    import labor_rag.generation.intent as intent
    import labor_rag.retrieval.rerank as ranking

    ev26 = Evidence("45-2019-qh14:d26", None, "Điều 26", "Lương thử việc 85%", "vector", 0.79,
                    document_id="45-2019-qh14", meta_dieu="26", meta_de_muc="Bộ luật số 45/2019/QH14")
    ev25 = Evidence("45-2019-qh14:d25", None, "Điều 25", "Thời gian thử việc 60 ngày", "vector", 0.77,
                    document_id="45-2019-qh14", meta_dieu="25", meta_de_muc="Bộ luật số 45/2019/QH14")
    ev24 = Evidence("45-2019-qh14:d24", None, "Điều 24", "Thử việc chung", "vector", 0.65,
                    document_id="45-2019-qh14", meta_dieu="24", meta_de_muc="Bộ luật số 45/2019/QH14")
    ev91 = Evidence("45-2019-qh14:d91", None, "Điều 91", "Mức lương tối thiểu", "vector", 0.61,
                    document_id="45-2019-qh14", meta_dieu="91", meta_de_muc="Bộ luật số 45/2019/QH14")
    ev56 = Evidence("38-2013-qh13:d56", None, "Điều 56", "Học nghề", "vector", 0.59,
                    document_id="38-2013-qh13", meta_dieu="56", meta_de_muc="Luật số 38/2013/QH13")
    raw = [ev26, ev25, ev24, ev91, ev56]

    monkeypatch.setattr(intent, "is_legal_query", lambda *a, **kw: True)
    monkeypatch.setattr(ranking, "rerank", lambda q, items, **kw: items)
    monkeypatch.setattr(
        generation,
        "generate_answer",
        lambda q, items, **kw: (
            "Thời gian thử việc tối đa 60 ngày và lương ít nhất 85%.\n"
            "> Căn cứ: Khoản 2 Điều 25 Bộ luật số 45/2019/QH14\n"
            "> Căn cứ: Điều 26 Bộ luật số 45/2019/QH14"
        ),
    )

    cfg = Settings(_env_file=None, DATABASE_URL="sqlite://", REDIS_ENABLED=False,
                   UPLOAD_DIR=tmp_path / "u", INTERIM_DIR=tmp_path / "i", GEMINI_API_KEY="k")
    retriever = SimpleNamespace(retrieve=lambda *a, **kw: raw, graph_warning=None)
    result = ChatPipeline(retriever, AppendixCatalog(tmp_path), cfg).ask("Thử việc cao đẳng?")

    assert [e.meta_dieu for e in result["evidence"]] == ["26", "25"]
    assert result["pipeline_trace"]["step3_rerank"]["retained_count"] == 2
    assert result["pipeline_trace"]["step3_rerank"]["pruned_count"] == 3
    assert len(result["pipeline_trace"]["step3_rerank"]["pruned_citations"]) == 3


def test_filter_cited_evidence_keeps_amended_base_article():
    amend = Evidence("70-2023-nd-cp:d1", None, "Điều 1", "Sửa đổi", "amendment",
                     document_id="70-2023-nd-cp", meta_dieu="1", meta_de_muc="Nghị định số 70/2023/NĐ-CP")
    base = Evidence("152-2020-nd-cp:d3", None, "Điều 3", "Gốc", "vector", 0.8,
                    document_id="152-2020-nd-cp", meta_dieu="3", meta_de_muc="Nghị định số 152/2020/NĐ-CP",
                    amendments=[amend])
    other = Evidence("152-2020-nd-cp:d4", None, "Điều 4", "Khác", "vector", 0.7,
                     document_id="152-2020-nd-cp", meta_dieu="4", meta_de_muc="Nghị định số 152/2020/NĐ-CP")

    answer = "Áp dụng theo Điều 1 Nghị định số 70/2023/NĐ-CP."
    assert verify_citations(answer, [base, other])["all_verified"]
    assert filter_cited_evidence(answer, [base, other]) == [base]


def test_settings_drive_retriever_thresholds_and_chat_pipeline_defaults(tmp_path, monkeypatch):
    import labor_rag.generation.answer as generation
    import labor_rag.generation.intent as intent
    import labor_rag.retrieval.rerank as ranking

    cfg = Settings(
        _env_file=None,
        DATABASE_URL="sqlite://",
        REDIS_ENABLED=False,
        UPLOAD_DIR=tmp_path / "u",
        INTERIM_DIR=tmp_path / "i",
        GEMINI_API_KEY="k",
        QDRANT_URL="http://localhost:6333",
        NEO4J_URI="bolt://localhost:7687",
        RETRIEVAL_TOP_K=6,
        ADAPTIVE_SCORE_RATIO=0.65,
        ADAPTIVE_MIN_SCORE=0.35,
        COUPLED_GRAPH_DECAY=0.85,
        RERANK_TOP_N=2,
    )
    seen = {}

    class FakeQdrant:
        def __init__(self, **kw): pass
        def query_points(self, **kwargs):
            seen["qdrant_limit"] = kwargs["limit"]
            return SimpleNamespace(points=[
                make_point("45-2019-qh14:d25", 0.80, dieu="25"),
                make_point("45-2019-qh14:d26", 0.60, dieu="26"),
                make_point("45-2019-qh14:d24", 0.45, dieu="24"),  # below 0.80 * 0.65 = 0.52 -> pruned
            ])
        def close(self): pass

    import labor_rag.retrieval.hybrid_retrieve as hr
    monkeypatch.setattr(hr, "QdrantClient", FakeQdrant)
    monkeypatch.setattr(hr, "create_neo4j_driver", lambda *a, **k: SimpleNamespace(close=lambda: None))
    retriever = HybridRetriever(settings=cfg, model=SimpleNamespace(encode=lambda *a, **kw: SimpleNamespace(tolist=lambda: [0.1, 0.2])))
    results = retriever.vector_search("thử việc")
    assert seen["qdrant_limit"] == 6
    assert [e.meta_dieu for e in results] == ["25", "26"]

    class FakeSession:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def run(self, query, **kwargs):
            return [{"seed_mapc": "m1", "mapc": "m2", "ten": "Điều 2"}]

    retriever.neo4j = SimpleNamespace(session=lambda **kw: FakeSession())
    g_hits = retriever.graph_expand(["m1"], seed_scores={"m1": 0.8})
    assert g_hits[0].score == round(0.8 * 0.85, 4)

    monkeypatch.setattr(intent, "is_legal_query", lambda *a, **kw: True)
    monkeypatch.setattr(ranking, "rerank", lambda q, items, **kw: seen.setdefault("rerank_top_n", kw.get("top_n")) and items[:kw["top_n"]] if False else (seen.__setitem__("rerank_top_n", kw.get("top_n")) or items[:1]))
    monkeypatch.setattr(generation, "generate_answer", lambda q, items, **kw: "> Căn cứ: Điều 25 Bộ luật số 45/2019/QH14")
    fake_retriever = SimpleNamespace(retrieve=lambda q, **kw: seen.__setitem__("retrieve_top_k", kw.get("top_k")) or results, graph_warning=None)
    ChatPipeline(fake_retriever, AppendixCatalog(tmp_path), cfg).ask("Thử việc?")
    assert seen["retrieve_top_k"] == 6
    assert seen["rerank_top_n"] == 2
