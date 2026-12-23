"""Hybrid retrieval: vector search on Qdrant (semantic match) + 1-hop graph
expansion on Neo4j (CONTAINS/PART_OF for chapter context, REFERS_TO for the
Dieu Phap dien links, CITES_COMPONENT / IMPLEMENTS_COMPONENT for the khoan a
hit's khoan refer to in their text, e.g. "theo quy định tại khoản 3 Điều 147
của Bộ luật Lao động": only that khoan's text is added, not the whole Dieu). Corresponds to the "Vector
Retrieval + Graph Retrieval -> Hybrid Retrieval" stage of the pipeline.

Chunks follow schema v5 (docs/SYSTEM.md, section 4): a long Dieu is stored as
parts "<doc>:d35:p1", ":p2", ...; vector hits are grouped per Dieu and only
provisions in force today are searched.

Amendments come from the graph: for each Dieu found, Neo4j gives the
amendments of its source Dieu (SourceComponent -[:HAS_AMENDMENT]->
AmendmentEvent -[:AMENDING_COMPONENT]-> the amending Dieu or khoan) dated
after the Dieu's version_date, i.e. not consolidated into its text yet. Their
chunks are attached as Evidence.amendments, so they stay with the Dieu
through reranking and the prompt can put them first
(docs/SYSTEM.md, sections 6 and 9).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date

from qdrant_client import QdrantClient
from qdrant_client.models import DatetimeRange, FieldCondition, Filter, IsNullCondition, MatchAny, MatchValue, PayloadField
from dotenv import load_dotenv

from labor_rag.ingest.chunk_schema import article_id, citation, join_parts, make_chunk_id, part_number
from labor_rag.services.neo4j import create_neo4j_driver

load_dotenv()

MODEL_NAME = os.getenv("EMBEDDING_MODEL", "BAAI/bge-m3")
COLLECTION = os.getenv("QDRANT_COLLECTION", "legal_ld_v5_bge")
QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")
NEO4J_URI = os.getenv("NEO4J_URI", "bolt://localhost:7687")
NEO4J_AUTH = (os.getenv("NEO4J_USER", "neo4j"), os.getenv("NEO4J_PASSWORD", "labor_rag_pw"))
NEO4J_DATABASE = os.getenv("NEO4J_DATABASE", "neo4j")
DATASET_ID = os.getenv("DATASET_ID", "lao_dong_v5")
# Maximum chunk budget per vector query; only clearly off-topic tails are pruned here
# so LLM reranking and post-generation verification do the precision filtering.
DEFAULT_MAX_CHUNKS = 8
ADAPTIVE_SCORE_RATIO = 0.55
ADAPTIVE_MIN_SCORE = 0.30
COUPLED_GRAPH_DECAY = 0.92


def select_adaptive_hits(
    hits: list,
    max_chunks: int = DEFAULT_MAX_CHUNKS,
    *,
    min_ratio: float = ADAPTIVE_SCORE_RATIO,
    min_score: float = ADAPTIVE_MIN_SCORE,
) -> list:
    """Keep up to max_chunks hits, dropping only clear low-similarity noise tails."""
    capped = list(hits)[:max(0, max_chunks)]
    if len(capped) <= 1:
        return capped
    top_score = float(getattr(capped[0], "score", 0.0) or 0.0)
    if top_score <= 0:
        return capped
    floor = max(min_score, top_score * min_ratio)
    kept = [capped[0]]
    for hit in capped[1:]:
        score = float(getattr(hit, "score", 0.0) or 0.0)
        if score < floor:
            break
        kept.append(hit)
    return kept


@dataclass
class Evidence:
    chunk_id: str
    mapc: str | None
    ten: str
    text: str
    source: str  # "vector" | "graph:REFERS_TO" | "graph:PART_OF"
    score: float = 0.0
    document_id: str | None = None
    meta_dieu: str | None = None
    meta_khoan: str | None = None
    meta_de_muc: str | None = None
    version_date: str | None = None
    amendments: list["Evidence"] = field(default_factory=list)  # parts that amend this Dieu after version_date
    change: str | None = None  # on an amendment: "sửa đổi, bổ sung khoản 2"
    chunk_type: str = "article"
    appendix_id: str | None = None
    appendix_number: str | None = None
    document_number: str | None = None
    artifact_ids: list[str] = field(default_factory=list)
    locator: dict = field(default_factory=dict)
    source_url: str | None = None

    @property
    def citation(self) -> str:
        """'Điều 35 khoản 4-5 Nghị định số 145/2020/NĐ-CP'."""
        return citation(vars(self))

    @classmethod
    def from_payload(cls, payload: dict, source: str, score: float = 0.0) -> "Evidence":
        return cls(
            chunk_id=payload["chunk_id"],
            mapc=payload.get("mapc"),
            ten=payload.get("ten") or "",
            text=payload.get("text") or "",
            source=source,
            score=score,
            document_id=payload.get("document_id"),
            meta_dieu=payload.get("meta_dieu"),
            meta_khoan=payload.get("meta_khoan"),
            meta_de_muc=payload.get("meta_de_muc"),
            version_date=payload.get("version_date"),
            chunk_type=payload.get("chunk_type", "article"),
            appendix_id=payload.get("appendix_id"),
            appendix_number=payload.get("appendix_number"),
            document_number=payload.get("document_number"),
            artifact_ids=payload.get("artifact_ids", []),
            locator=payload.get("locator", {}),
            source_url=payload.get("source_url"),
        )


# Amendments of the source Dieu behind each hit, dated after the hit's
# version_date (the ones its text does not include yet).
PENDING_AMENDMENTS = """
UNWIND $keys AS key
MATCH (s:SourceComponent {dataset_id: $dataset_id, document_id: key.document_id, article_number: key.meta_dieu})
      -[:HAS_AMENDMENT]->(e:AmendmentEvent)-[:AMENDING_COMPONENT]->(c:SourceComponent)
WHERE e.date IS NOT NULL AND (key.version_date IS NULL OR e.date > key.version_date)
RETURN key.index AS index, e.date AS date, e.actions AS actions, e.scope AS scope,
       c.document_id AS document_id, c.article_number AS article_number, c.clause_number AS clause_number
ORDER BY index, date
"""

# Source Dieu / khoan / diem that the khoan of each hit (or the Dieu, for a
# hit that is a whole Dieu) refer to in their text.
REFERENCED_COMPONENTS = """
UNWIND $keys AS key
MATCH (c:SourceComponent {dataset_id: $dataset_id, document_id: key.document_id, article_number: key.meta_dieu})
WHERE c.point_number IS NULL AND (key.khoans IS NULL OR c.clause_number IS NULL OR c.clause_number IN key.khoans)
MATCH (c)-[r:CITES_COMPONENT|IMPLEMENTS_COMPONENT]->(t:SourceComponent)
WHERE t.article_number IS NOT NULL AND NOT (t.document_id = key.document_id AND t.article_number = key.meta_dieu)
OPTIONAL MATCH (k:SourceComponent)-[:CONTAINS]->(t) WHERE t.point_number IS NOT NULL
RETURN DISTINCT key.index AS index, 1 AS hop, type(r) AS relation, t.document_id AS document_id,
       t.article_number AS article_number, t.clause_number AS clause_number, t.point_number AS point_number,
       coalesce(t.text, k.text) AS text
UNION
UNWIND $keys AS key
MATCH (c:SourceComponent {dataset_id: $dataset_id, document_id: key.document_id, article_number: key.meta_dieu})
WHERE c.point_number IS NULL AND (key.khoans IS NULL OR c.clause_number IS NULL OR c.clause_number IN key.khoans)
MATCH (c)-[r:CITES_COMPONENT|IMPLEMENTS_COMPONENT]->(t:SourceComponent)
WHERE t.article_number IS NOT NULL AND NOT (t.document_id = key.document_id AND t.article_number = key.meta_dieu)
// Hop 2: follow intra-article citations within the same Dieu
MATCH (t)-[r2:CITES_COMPONENT]->(t2:SourceComponent)
WHERE t2.document_id = t.document_id AND t2.article_number = t.article_number
  AND NOT (t2.clause_number = t.clause_number AND coalesce(t2.point_number, '') = coalesce(t.point_number, ''))
OPTIONAL MATCH (k2:SourceComponent)-[:CONTAINS]->(t2) WHERE t2.point_number IS NOT NULL
RETURN DISTINCT key.index AS index, 2 AS hop, type(r2) AS relation, t2.document_id AS document_id,
       t2.article_number AS article_number, t2.clause_number AS clause_number, t2.point_number AS point_number,
       coalesce(t2.text, k2.text) AS text
"""


def khoans_of(meta_khoan: str | None) -> list[str] | None:
    """'1-8' -> ['1', ..., '8']; '3' -> ['3']; None (a whole Dieu) -> None."""
    if not meta_khoan:
        return None
    start, _, end = str(meta_khoan).partition("-")
    if end and start.isdigit() and end.isdigit():
        return [str(number) for number in range(int(start), int(end) + 1)]
    return [start, end] if end else [start]


def referenced_evidence(row: dict, payloads: list[dict]) -> Evidence | None:
    """Evidence for one REFERENCED_COMPONENTS row: the referenced khoan's text
    (the whole Dieu when the reference names no khoan), with the chunk fields
    of the in-force Dieu; None when that Dieu is not indexed or not in force."""
    parts = sorted(
        (p for p in payloads if p.get("document_id") == row["document_id"] and p.get("meta_dieu") == row["article_number"]),
        key=lambda payload: part_number(payload["chunk_id"]),
    )
    if not parts:
        return None
    source = "graph:IMPLEMENTS" if row["relation"] == "IMPLEMENTS_COMPONENT" else "graph:CITES"
    evidence = Evidence.from_payload(parts[0], source)
    evidence.chunk_id = make_chunk_id(row["document_id"], row["article_number"])
    evidence.meta_khoan = row["clause_number"]
    evidence.text = (row.get("text") if row["clause_number"] else None) or join_parts([p["text"] for p in parts])
    if row.get("point_number"):
        evidence.change = f"điểm {row['point_number']}"
    return evidence


ACTION_WORDS = {"sua_doi": "sửa đổi", "bo_sung": "bổ sung", "bai_bo": "bãi bỏ", "thay_cum_tu": "thay cụm từ"}


def change_text(actions: list[str] | None, scope: str | None) -> str:
    """['sua_doi', 'bo_sung'] + 'khoản 2' -> 'sửa đổi, bổ sung khoản 2'."""
    words = ", ".join(ACTION_WORDS.get(action, action) for action in actions or [])
    return " ".join(part for part in [words, scope] if part)


def amending_parts(payloads: list[dict], document_id: str, article_number: str, clause_number: str | None) -> list[dict]:
    """Chunks of the amending Dieu, only its khoan when the graph names one, in order."""
    parts = [
        payload
        for payload in payloads
        if payload.get("document_id") == document_id
        and payload.get("meta_dieu") == article_number
        and (clause_number is None or payload.get("meta_khoan") == clause_number)
    ]
    return sorted(parts, key=lambda payload: part_number(payload["chunk_id"]))


def in_force(today: date | None = None) -> Filter:
    """still_valid AND (effective_from_date <= today OR IS NULL) AND
    (effective_to_date > today OR IS NULL): a replaced document stays in force
    until the day its replacement takes effect."""
    today = today or date.today()
    return Filter(
        must=[
            FieldCondition(key="still_valid", match=MatchValue(value=True)),
            Filter(
                should=[
                    FieldCondition(key="effective_from_date", range=DatetimeRange(lte=today.isoformat())),
                    IsNullCondition(is_null=PayloadField(key="effective_from_date")),
                ]
            ),
            Filter(
                should=[
                    FieldCondition(key="effective_to_date", range=DatetimeRange(gt=today.isoformat())),
                    IsNullCondition(is_null=PayloadField(key="effective_to_date")),
                ]
            ),
        ]
    )


class ModalQueryEncoder:
    def encode(self, query: str, normalize_embeddings: bool = True):
        from labor_rag.ingest.embed_and_index import embed_modal
        return next(embed_modal([query], MODEL_NAME, 32768, 1))[1][0]


class HybridRetriever:
    def __init__(self, collection: str | None = None, *, embedding_backend: str | None = None,
                 settings=None, model=None) -> None:
        from labor_rag.settings import Settings
        from labor_rag.services.embedding import EmbeddingProvider
        self.settings = settings or Settings()
        config = self.settings
        if not config.QDRANT_URL or not config.NEO4J_URI:
            raise ValueError("Configure QDRANT_URL and NEO4J_URI before retrieval.")
        self.database = config.NEO4J_DATABASE
        self.dataset_id = config.DATASET_ID
        self.model_name = config.EMBEDDING_MODEL
        self.backend = embedding_backend or config.query_backend
        self.model = model or EmbeddingProvider(config, backend=self.backend)
        self.collection = collection or config.QDRANT_COLLECTION
        self.qdrant = QdrantClient(url=config.QDRANT_URL, api_key=config.QDRANT_API_KEY or None,
                                   timeout=config.QDRANT_TIMEOUT)
        self.neo4j = create_neo4j_driver(config.NEO4J_URI,
            auth=(config.NEO4J_USER, config.NEO4J_PASSWORD), connection_timeout=8,
            max_transaction_retry_time=2)
        self.max_chunks = config.RETRIEVAL_TOP_K
        self.adaptive_score_ratio = config.ADAPTIVE_SCORE_RATIO
        self.adaptive_min_score = config.ADAPTIVE_MIN_SCORE
        self.coupled_graph_decay = config.COUPLED_GRAPH_DECAY
        self.graph_warning: str | None = None

    def close(self) -> None:
        self.neo4j.close()
        self.qdrant.close()

    def vector_search(self, query: str, top_k: int | None = None) -> list[Evidence]:
        """Adaptive retrieval within at most top_k chunks, grouped by Dieu."""
        limit = getattr(self, "max_chunks", DEFAULT_MAX_CHUNKS) if top_k is None else top_k
        ratio = getattr(self, "adaptive_score_ratio", ADAPTIVE_SCORE_RATIO)
        floor_min = getattr(self, "adaptive_min_score", ADAPTIVE_MIN_SCORE)
        vector = self.model.encode(query, normalize_embeddings=True).tolist()
        hits = self.qdrant.query_points(
            collection_name=self.collection, query=vector, query_filter=in_force(), limit=limit
        ).points
        selected = select_adaptive_hits(hits, max_chunks=limit, min_ratio=ratio, min_score=floor_min)
        best: dict[str, Evidence] = {}
        for h in selected:  # sorted by score, so the first part seen is the best one
            key = article_id(h.payload["chunk_id"])
            if key not in best:
                best[key] = Evidence.from_payload(h.payload, "vector", h.score)
        return list(best.values())

    def graph_expand(
        self,
        mapcs: list[str],
        limit_per_node: int = 5,
        seed_scores: dict[str, float] | None = None,
    ) -> list[Evidence]:
        """1-hop REFERS_TO expansion from a set of seed Dieu MAPCs, restricted
        to nodes that actually have content (content_available=True) since
        stub nodes outside the ingested domain have no text to show yet."""
        query = """
        UNWIND $mapcs AS seed
        MATCH (a:Dieu {id: seed})-[:REFERS_TO]->(b:Dieu {content_available: true})
        WHERE $dataset_id IS NULL
           OR (a.dataset_id = $dataset_id AND b.dataset_id = $dataset_id)
        RETURN DISTINCT a.id AS seed_mapc, b.id AS mapc, b.ten AS ten
        LIMIT $limit
        """
        with self.neo4j.session(database=getattr(self, "database", NEO4J_DATABASE)) as session:
            rows = session.run(
                query,
                mapcs=mapcs,
                limit=limit_per_node * len(mapcs),
                dataset_id=getattr(self, "dataset_id", DATASET_ID),
            )
            by_mapc: dict[str, Evidence] = {}
            decay = getattr(self, "coupled_graph_decay", COUPLED_GRAPH_DECAY)
            for r in rows:
                target_mapc = r["mapc"]
                seed_score = (seed_scores or {}).get(r.get("seed_mapc"), 0.0)
                coupled = round(seed_score * decay, 4) if seed_score > 0 else 0.0
                existing = by_mapc.get(target_mapc)
                if existing is None:
                    by_mapc[target_mapc] = Evidence(
                        chunk_id="",  # filled in by hydrate_from_qdrant()
                        mapc=target_mapc,
                        ten=r["ten"],
                        text="",
                        source="graph:REFERS_TO",
                        score=coupled,
                    )
                elif coupled > existing.score:
                    existing.score = coupled
            return list(by_mapc.values())

    def hydrate_from_qdrant(self, evidences: list[Evidence]) -> None:
        """Fill in the chunk fields of graph-expanded evidence (which only has
        mapc/ten from Neo4j) from Qdrant, joining every part of a split Dieu.
        Evidence whose Dieu is not in force stays empty."""
        for ev in evidences:
            if ev.text:
                continue
            points, _ = self.qdrant.scroll(
                collection_name=self.collection,
                scroll_filter=Filter(must=[FieldCondition(key="mapc", match=MatchValue(value=ev.mapc)), in_force()]),
                limit=64,
                with_payload=True,
            )
            if not points:
                continue
            payloads = sorted((p.payload for p in points), key=lambda payload: part_number(payload["chunk_id"]))
            hydrated = Evidence.from_payload(payloads[0], ev.source, ev.score)
            hydrated.chunk_id = article_id(hydrated.chunk_id)
            hydrated.meta_khoan = None
            hydrated.text = join_parts([payload["text"] for payload in payloads])
            vars(ev).update(vars(hydrated))

    def in_force_payloads(self, document_ids: list[str]) -> list[dict]:
        """Every chunk in force of these documents."""
        payloads: list[dict] = []
        offset = None
        while True:
            points, offset = self.qdrant.scroll(
                collection_name=self.collection,
                scroll_filter=Filter(must=[FieldCondition(key="document_id", match=MatchAny(any=document_ids)), in_force()]),
                limit=256,
                offset=offset,
                with_payload=True,
            )
            payloads += [point.payload for point in points if point.payload]
            if offset is None:
                return payloads

    def reference_expand(self, evidences: list[Evidence], limit_per_node: int = 5) -> list[Evidence]:
        """The khoan (or Dieu) that each hit refers to in its text, in force."""
        keys = [
            {"index": i, "document_id": ev.document_id, "meta_dieu": ev.meta_dieu, "khoans": khoans_of(ev.meta_khoan)}
            for i, ev in enumerate(evidences)
            if ev.document_id and ev.meta_dieu
        ]
        if not keys:
            return []
        with self.neo4j.session(database=getattr(self, "database", NEO4J_DATABASE)) as session:
            rows = [dict(row) for row in session.run(REFERENCED_COMPONENTS, keys=keys, dataset_id=getattr(self, "dataset_id", DATASET_ID))]
        document_ids = sorted({row["document_id"] for row in rows if row["document_id"]})
        payloads = self.in_force_payloads(document_ids) if document_ids else []
        found: list[Evidence] = []
        per_hit: dict[int, int] = {}
        seen: set[tuple] = set()
        for row in rows:
            key = (row["document_id"], row["article_number"], row["clause_number"], row.get("point_number"))
            if key in seen or per_hit.get(row["index"], 0) >= limit_per_node:
                continue
            evidence = referenced_evidence(row, payloads)
            if evidence:
                decay = getattr(self, "coupled_graph_decay", COUPLED_GRAPH_DECAY)
                seed_score = evidences[row["index"]].score
                if seed_score > 0:
                    evidence.score = round(seed_score * decay, 4)
                seen.add(key)
                per_hit[row["index"]] = per_hit.get(row["index"], 0) + 1
                found.append(evidence)
        return found

    def pending_amendments(self, evidences: list[Evidence]) -> list[dict]:
        """Rows of PENDING_AMENDMENTS; `index` is the position in evidences."""
        keys = [
            {"index": i, "document_id": ev.document_id, "meta_dieu": ev.meta_dieu, "version_date": ev.version_date}
            for i, ev in enumerate(evidences)
            if ev.document_id and ev.meta_dieu
        ]
        if not keys:
            return []
        with self.neo4j.session(database=getattr(self, "database", NEO4J_DATABASE)) as session:
            return [dict(row) for row in session.run(PENDING_AMENDMENTS, keys=keys, dataset_id=getattr(self, "dataset_id", DATASET_ID))]

    def attach_amendments(self, evidences: list[Evidence]) -> None:
        """Fill Evidence.amendments with the chunks (in force) of the pending amendments."""
        rows = self.pending_amendments(evidences)
        document_ids = sorted({row["document_id"] for row in rows if row["document_id"]})
        if not document_ids:
            return
        payloads = self.in_force_payloads(document_ids)
        for row in rows:
            parts = amending_parts(payloads, row["document_id"], row["article_number"], row["clause_number"])
            if not parts:
                continue  # the amending document is not indexed (or not in force)
            amendment = Evidence.from_payload(parts[0], "amendment")
            amendment.chunk_id = article_id(parts[0]["chunk_id"])
            amendment.meta_khoan = row["clause_number"]
            amendment.text = join_parts([part["text"] for part in parts])
            amendment.change = change_text(row["actions"], row["scope"])
            evidences[row["index"]].amendments.append(amendment)

    def retrieve(self, query: str, top_k: int | None = None, graph_limit_per_node: int = 3) -> list[Evidence]:
        vector_hits = self.vector_search(query, top_k=top_k)
        seed_mapcs = [e.mapc for e in vector_hits if e.mapc]
        seed_scores = {e.mapc: e.score for e in vector_hits if e.mapc}
        from neo4j.exceptions import Neo4jError, ServiceUnavailable, SessionExpired
        self.graph_warning = None
        try:
            graph_hits = (
                self.graph_expand(seed_mapcs, limit_per_node=graph_limit_per_node, seed_scores=seed_scores)
                if seed_mapcs else []
            )
            self.hydrate_from_qdrant(graph_hits)
            reference_hits = self.reference_expand(vector_hits, limit_per_node=graph_limit_per_node)
        except (Neo4jError, ServiceUnavailable, SessionExpired) as exc:
            self.graph_warning = f"Neo4j unavailable: {type(exc).__name__}; vector retrieval remains available."
            graph_hits, reference_hits = [], []

        seen = {article_id(e.chunk_id) for e in vector_hits}
        merged = list(vector_hits)
        for e in reference_hits + graph_hits:
            if e.text and article_id(e.chunk_id) not in seen:
                merged.append(e)
                seen.add(article_id(e.chunk_id))
        if not self.graph_warning:
            try:
                self.attach_amendments(merged)
            except (Neo4jError, ServiceUnavailable, SessionExpired) as exc:
                self.graph_warning = f"Amendment lookup unavailable: {type(exc).__name__}"
        return merged


if __name__ == "__main__":
    import sys

    sys.stdout.reconfigure(encoding="utf-8")
    retriever = HybridRetriever()
    try:
        query = "Người lao động thử việc có được trả lương không?"
        results = retriever.retrieve(query)
        print(f"Query: {query}\n")
        for e in results:
            print(f"[{e.source}] {e.ten} (score={e.score:.3f})")
            print(f"  {e.citation}  ({e.chunk_id})")
            for amendment in e.amendments:
                print(f"  sửa đổi bởi {amendment.citation}  ({amendment.chunk_id})")
            print()
    finally:
        retriever.close()
