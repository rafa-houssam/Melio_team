"""Adapter from Team 2 (HTTP / python function / chunks file) to the RAGClient protocol.

Owner: Developer B.
"""

from __future__ import annotations

from wb.contracts import Chunk, Language


class FileRAGClient:
    async def search(self, query: str, language: Language, top_k: int = 8) -> list[Chunk]:
        raise NotImplementedError  # day 1, 10:00-11:00 (B), BM25 over the chunk file
