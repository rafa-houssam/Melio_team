"""ChunkStore: load JSONL chunks, index by (text_id, article) and text_number, BM25 over embed_text.

Owner: Developer B.
"""

from __future__ import annotations

from wb.contracts import Chunk


class FileChunkStore:
    def __init__(self, path: str) -> None:
        raise NotImplementedError  # day 1, 10:00-11:00 (B)

    def get(self, chunk_id: str) -> Chunk | None: ...
    def article(self, text_id: str, article: str) -> list[Chunk]: ...
    def find_text(self, text_number: str) -> list[str]: ...
    def exists(self, chunk_id: str) -> bool: ...
