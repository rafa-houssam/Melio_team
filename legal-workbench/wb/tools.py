"""The 5 read-only tools, the registry (argument validation, call cap) and evidence tracking.

Owner: Developer B.
"""

from __future__ import annotations

from wb.contracts import Chunk, Language


async def search_legal_corpus(query: str, language: Language, top_k: int = 8) -> list[Chunk]: ...
async def get_article_context(chunk_id: str) -> list[Chunk]: ...
async def verify_legal_reference(text_number: str, article: str) -> list[str]: ...  # chunk IDs, [] if none
async def read_attachment(field: str) -> str: ...
async def segment_text(source: str, ref: str) -> list[dict]: ...
