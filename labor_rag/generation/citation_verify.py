"""Citation Verification: check every "Dieu N ..." citation the LLM's answer
mentions against the Dieu actually retrieved (meta_dieu + source document),
flagging anything that doesn't match as unverified -- a guard against citation
hallucination before the answer is returned to the user.
"""
from __future__ import annotations

import re

from labor_rag.ingest.chunk_schema import make_document_id
from labor_rag.retrieval.hybrid_retrieve import Evidence

CITE_RE = re.compile(r"Điều\s+(\d+[a-zđ]?)(?![\w.])")
# A document number named right after the Dieu: "Điều 35 khoản 2 Nghị định số 145/2020/NĐ-CP".
SO_HIEU_RE = re.compile(r"\d+/\d{4}/[\wĐđ-]+")
SO_HIEU_WINDOW = 120
APPENDIX_RE = re.compile(r"Phụ\s*lục\s+(\d+[ab]?|[IVXLCDM]+[ab]?)(?!\w)", re.IGNORECASE)


def _parse_citations(answer: str) -> list[tuple[str, str | None, str, str]]:
    """Extract (kind, doc_id_or_none, key, display_label) tuples from answer text."""
    from labor_rag.appendices.labels import canonical_label

    parsed: list[tuple[str, str | None, str, str]] = []
    for match in APPENDIX_RE.finditer(answer):
        label = match[1]
        tail = re.split(r"Phụ\s*lục|Điều\s+\d", answer[match.end():match.end() + SO_HIEU_WINDOW], maxsplit=1, flags=re.I)[0]
        number = SO_HIEU_RE.search(tail)
        key = canonical_label(label)
        if number:
            parsed.append(("appendix", make_document_id(number[0]), key, f"Phụ lục {label} {number[0]}"))
        else:
            parsed.append(("appendix", None, key, f"Phụ lục {label}"))
    for match in CITE_RE.finditer(answer):
        dieu = match.group(1)
        # Only look up to the next "Điều" so one citation's document is not
        # attributed to the previous one.
        tail = answer[match.end():match.end() + SO_HIEU_WINDOW].split("Điều", 1)[0]
        so_hieu = SO_HIEU_RE.search(tail)
        if so_hieu:
            parsed.append(("dieu", make_document_id(so_hieu.group(0)), dieu, f"Điều {dieu} {so_hieu.group(0)}"))
        else:
            parsed.append(("dieu", None, dieu, f"Điều {dieu}"))
    return parsed


def _item_matches(item: Evidence, kind: str, doc_id: str | None, key: str) -> bool:
    if kind == "appendix":
        if not (item.appendix_id and item.appendix_number and re.fullmatch(r"\d+[ab]?|[IVXLCDM]+[ab]?", item.appendix_number, re.I)):
            return False
        from labor_rag.appendices.labels import canonical_label
        return canonical_label(item.appendix_number) == key and (doc_id is None or item.document_id == doc_id)
    return item.meta_dieu == key and (doc_id is None or item.document_id == doc_id)


def filter_cited_evidence(answer: str, evidences: list[Evidence]) -> list[Evidence]:
    """Keep only evidence items (directly or via attached amendments) cited in answer."""
    parsed = _parse_citations(answer)
    if not parsed:
        return []
    kept: list[Evidence] = []
    for ev in evidences:
        candidates = [ev, *ev.amendments]
        if any(_item_matches(item, kind, doc_id, key) for kind, doc_id, key, _ in parsed for item in candidates):
            kept.append(ev)
    return kept


def verify_citations(answer: str, evidences: list[Evidence]) -> dict:
    evidences = evidences + [amendment for e in evidences for amendment in e.amendments]
    retrieved = {(e.document_id, e.meta_dieu) for e in evidences if e.meta_dieu}
    retrieved_dieu = {dieu for _, dieu in retrieved}

    cited: dict[str, bool] = {}
    from labor_rag.appendices.labels import canonical_label
    retrieved_appendices = {(e.document_id, canonical_label(e.appendix_number)) for e in evidences
                            if e.appendix_id and e.appendix_number and re.fullmatch(r"\d+[ab]?|[IVXLCDM]+[ab]?",e.appendix_number,re.I)}
    for kind, doc_id, key, label in _parse_citations(answer):
        if kind == "appendix":
            if doc_id is not None:
                ok = (doc_id, key) in retrieved_appendices
            else:
                matches = {doc for doc, value in retrieved_appendices if value == key}
                ok = len(matches) == 1
        elif doc_id is not None:
            ok = (doc_id, key) in retrieved
        else:
            ok = key in retrieved_dieu
        cited[label] = cited.get(label, False) or ok

    verified = sorted(label for label, ok in cited.items() if ok)
    unverified = sorted(label for label, ok in cited.items() if not ok)
    return {
        "verified": verified,
        "unverified": unverified,
        "all_verified": not unverified,
    }
