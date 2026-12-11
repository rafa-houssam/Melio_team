"""Adapter from Team 2 (HTTP / python function / chunks file) to the RAGClient protocol.

Owner: Developer B.

Iteration 1 ships the file mode: BM25 over Team 2's chunks file. The HTTP mode is Iteration 7.
"""

from __future__ import annotations

import asyncio
import random
from collections import OrderedDict
from pathlib import Path
from typing import Any

from rank_bm25 import BM25Okapi

from wb.chunks import FileChunkStore
from wb.config import ROOT
from wb.contracts import Chunk, Language, RAGClient
from wb.textnorm import normalize, normalize_text_number, text_numbers, tokenize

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


class RAGUnavailable(Exception):
    """The retrieval service failed after every retry. The gate maps it to RAG_UNAVAILABLE: a task never
    answers or refuses as 'not covered' because retrieval was down."""


class RetryingRAGClient:
    """Timeout per search + retries with backoff on any error; then RAGUnavailable."""

    def __init__(self, inner: RAGClient, timeout_s: float = 8.0, retries: int = 2, backoff_s: float = 0.25) -> None:
        self.inner, self.timeout_s, self.retries, self.backoff_s = inner, timeout_s, retries, backoff_s
        self.failures = 0

    async def search(self, query: str, language: Language, top_k: int = 8) -> list[Chunk]:
        last = ""
        for attempt in range(1 + self.retries):
            try:
                return await asyncio.wait_for(self.inner.search(query, language, top_k), timeout=self.timeout_s)
            except Exception as exc:  # noqa: BLE001 - any transport/server error is retried, then reported
                self.failures += 1
                last = f"{type(exc).__name__}: {exc}"
                if attempt < self.retries:
                    await asyncio.sleep(self.backoff_s * (2 ** attempt))
        raise RAGUnavailable(f"search failed after {1 + self.retries} attempts ({last})")


class CachedRAGClient:
    """LRU cache of search results keyed by (normalized query, language, top_k). Shared by all tasks of a run:
    parallel tasks on the same text often search the same terms. Failures are never cached."""

    def __init__(self, inner: RAGClient, maxsize: int = 512) -> None:
        self.inner, self.maxsize = inner, maxsize
        self._cache: OrderedDict[tuple[str, str, int], list[Chunk]] = OrderedDict()
        self.hits = self.misses = 0

    async def search(self, query: str, language: Language, top_k: int = 8) -> list[Chunk]:
        key = (" ".join(normalize(query).split()), language, top_k)
        if key in self._cache:
            self._cache.move_to_end(key)
            self.hits += 1
            return list(self._cache[key])
        self.misses += 1
        result = await self.inner.search(query, language, top_k)
        self._cache[key] = list(result)
        if len(self._cache) > self.maxsize:
            self._cache.popitem(last=False)
        return result


class FaultyRAGClient:
    """Test double: fails a share of searches (exception or hang), deterministically from a seed."""

    def __init__(self, inner: RAGClient, fail_rate: float = 0.1, seed: int = 0, hang_s: float = 0.0) -> None:
        self.inner, self.fail_rate, self.hang_s = inner, fail_rate, hang_s
        self._rng = random.Random(seed)
        self.injected = 0

    async def search(self, query: str, language: Language, top_k: int = 8) -> list[Chunk]:
        if self._rng.random() < self.fail_rate:
            self.injected += 1
            if self.hang_s:
                await asyncio.sleep(self.hang_s)
            raise ConnectionError("injected RAG fault")
        return await self.inner.search(query, language, top_k)


def wrap(inner: RAGClient, cfg: dict[str, Any]) -> RAGClient:
    """Production stack: cache over retry-with-timeout over the base client."""
    rag = cfg["rag"]
    retrying = RetryingRAGClient(inner, timeout_s=rag.get("search_timeout_s", 8), retries=rag.get("retries", 2),
                                 backoff_s=rag.get("retry_backoff_s", 0.25))
    return CachedRAGClient(retrying, maxsize=rag.get("cache_size", 512))


def make_rag_client(cfg: dict[str, Any], store: FileChunkStore | None = None) -> tuple[RAGClient, FileChunkStore]:
    """Build the RAG client named by `rag.mode` in config.yaml (wrapped with retry + cache), plus the chunk store."""
    rag = cfg["rag"]
    mode = rag.get("mode", "file")
    if mode != "file":
        raise NotImplementedError(f"rag.mode={mode!r} arrives in Iteration 7; use 'file'")
    if store is None:
        path = Path(rag["chunks_path"])
        store = FileChunkStore(path if path.is_absolute() else ROOT / path)
    return wrap(FileRAGClient(store), cfg), store
