"""Adapter from Team 2 (HTTP / python function / chunks file) to the RAGClient protocol.

Owner: Developer B.

Iteration 1 ships the file mode: BM25 over Team 2's chunks file. The HTTP mode is Iteration 7.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rank_bm25 import BM25Okapi

from wb.chunks import FileChunkStore
from wb.config import ROOT
from wb.contracts import Chunk, Language
from wb.textnorm import normalize_text_number, text_numbers, tokenize

# A query that names a text ("رقم 26-272") ranks that text's chunks first: score * (1 + boost).
TEXT_NUMBER_BOOST = 1.0


class FileRAGClient:
    """Keyword search over a local chunk store.

    `language` is the language of the query. It does not filter the corpus: Arabic and French
    tokens only match their own script, and an English query has to be translated by the
    Executor before it can match the corpus (the corpus is Arabic and French only).
    """

    def __init__(self, store: FileChunkStore) -> None:
        self.store = store
        self._chunks: list[Chunk] = store.all()
        corpus = [tokenize(ch.embed_text or ch.text) for ch in self._chunks]
        # BM25Okapi needs at least one token per document to compute lengths.
        self._bm25 = BM25Okapi([doc or ["∅"] for doc in corpus]) if self._chunks else None

    async def search(self, query: str, language: Language, top_k: int = 8) -> list[Chunk]:
        return self.search_sync(query, top_k)

    def search_sync(self, query: str, top_k: int = 8) -> list[Chunk]:
        tokens = tokenize(query)
        if not tokens or self._bm25 is None or top_k <= 0:
            return []
        scores = self._bm25.get_scores(tokens)
        named = {normalize_text_number(n) for n in text_numbers(query)}
        if named:
            for i, ch in enumerate(self._chunks):
                if ch.text_number and normalize_text_number(ch.text_number) in named:
                    scores[i] *= 1 + TEXT_NUMBER_BOOST
        ranked = sorted((i for i, s in enumerate(scores) if s > 0), key=lambda i: (-scores[i], self._chunks[i].id))
        return [self._chunks[i] for i in ranked[:top_k]]


def make_rag_client(cfg: dict[str, Any], store: FileChunkStore | None = None) -> tuple[FileRAGClient, FileChunkStore]:
    """Build the RAG client named by `rag.mode` in config.yaml, plus the chunk store it reads."""
    rag = cfg["rag"]
    mode = rag.get("mode", "file")
    if mode != "file":
        raise NotImplementedError(f"rag.mode={mode!r} arrives in Iteration 7; use 'file'")
    if store is None:
        path = Path(rag["chunks_path"])
        store = FileChunkStore(path if path.is_absolute() else ROOT / path)
    return FileRAGClient(store), store
