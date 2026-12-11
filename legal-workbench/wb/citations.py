"""Build citations and passage lists from chunk metadata. Never from LLM text.

Owner: Developer B.
"""

from __future__ import annotations

from wb.contracts import Chunk, Citation


def build_citations(chunk_ids: list[str], evidence: dict[str, Chunk]) -> list[Citation]:
    raise NotImplementedError  # day 1, 11:00-13:00 (B)
