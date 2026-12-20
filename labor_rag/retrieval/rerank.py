"""LLM-based rerank + prune: cut the hybrid candidate set down to the
top-N most relevant provisions before they're used as "Legal Evidence" in
the answer prompt.
"""
from __future__ import annotations

import json
import re

from labor_rag.generation.llm_client import complete
from labor_rag.retrieval.hybrid_retrieve import Evidence

SYSTEM = (
    "Bạn là chuyên gia pháp luật lao động Việt Nam. Nhiệm vụ: chọn lọc CHỈ những điều luật "
    "và phụ lục trực tiếp trả lời câu hỏi hoặc quy định điều kiện/ngoại lệ/sửa đổi bắt buộc cho câu hỏi, "
    "xếp theo độ liên quan giảm dần."
)


def rerank(query: str, evidences: list[Evidence], top_n: int = 5) -> list[Evidence]:
    if top_n <= 0:
        return []
    if len(evidences) <= 1:
        return evidences

    listing = "\n\n".join(
        f"{i}. [{e.citation}] {e.ten}\n{e.text[:400]}" for i, e in enumerate(evidences)
    )
    user = (
        f"Câu hỏi: {query}\n\n"
        f"Danh sách điều luật ứng viên:\n{listing}\n\n"
        f"Chỉ chọn các điều thực sự cần thiết để trả lời trực tiếp câu hỏi (thường 1-3 điều, tối đa {top_n} điều); "
        "loại bỏ các điều chỉ trùng từ khóa hoặc khác đối tượng/phạm vi áp dụng.\n"
        "Trả về CHỈ MỘT JSON array chứa các chỉ số (index, bắt đầu từ 0) theo độ liên quan giảm dần. "
        "Ví dụ: [0, 2]. Không giải thích gì thêm."
    )
    raw = complete(SYSTEM, user, max_tokens=200, reasoning="off")
    match = re.search(r"\[[\d,\s]*\]", raw)
    if not match:
        return evidences[:top_n]
    try:
        indices = json.loads(match.group(0))
    except json.JSONDecodeError:
        return evidences[:top_n]

    seen: set[int] = set()
    picked: list[Evidence] = []
    for idx in indices:
        if isinstance(idx, int) and 0 <= idx < len(evidences) and idx not in seen:
            seen.add(idx)
            picked.append(evidences[idx])
            if len(picked) >= top_n:
                break
    return picked or evidences[:top_n]
