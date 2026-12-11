# RAG contract between Team 1 and Team 2

Owner: Developer B. Any change of shape is announced to Team 2 before it is merged.
Status: **draft** — built from Team 2's sample (`data/chunks_ar.jsonl`, 2026-12-11). Questions Q6, Q7 and F1–F5 in `docs/questions.md` are still open.

## 1. Chunk format (what Team 2 sends)

One JSON object per chunk. `wb/contracts.py::Chunk` reads these field names directly and ignores fields it does not know, so Team 2 can add fields without breaking us. Removing or renaming a field breaks `pytest`.

| Field | Type | Required | Used for |
| --- | --- | --- | --- |
| `id` | string, `[A-Za-z0-9_\-:.]{1,128}`, stable until the competition | yes | passage ID in `answers.json` |
| `kind` | `article` \| `preamble` \| `individual` \| `table` \| `annex` | yes | citation shape, grouping |
| `lang` | `ar` \| `fr` | yes | language checks |
| `text` | string | yes | evidence shown to the Executor and the Judge |
| `embed_text` | string | no | keyword search (title + heading + text) |
| `text_id` | string, stable key of the legal text | yes | grouping, lookups |
| `text_type` | string (`مرسوم تنفيذي`, `décret exécutif`, ...) | yes | citation |
| `text_number` | string (`26-107`) or null | no | citation, `verify_legal_reference` |
| `text_title` | string | yes | citation when `text_number` is null |
| `article` | string (`"1"`, `"12"`) | for `kind=article` | citation, article lookup |
| `part`, `parts` | int | when an article is split | reading order |
| `annex`, `table`, `heading` | int / int / string | for annexes and tables | citation, grouping |
| `issue_year`, `issue_no`, `issue_date`, `pages` | int / int / ISO date / int[] | yes | provenance |

Citations are built only from `text_type`, `text_number`, `text_title`, `article`, `annex`, `table`, `heading` (`Chunk.citation()`).

## 2. Search (what Team 1 calls)

Team 1 needs exactly one operation. In file mode (`rag.mode: file`, the default) it runs locally as BM25 over `embed_text`. In HTTP mode (`rag.mode: http`, `wb/rag_client.py::HTTPRAGClient`) Team 1 expects:

```
POST {RAG_BASE_URL}/search
{"query": "<text>", "language": "ar" | "fr" | "en", "top_k": 8}

200 OK
{"results": [<chunk>, ...]}          # best first; a bare JSON list is also accepted
```

- `language` is the language of the query. Team 2 may search both corpora.
- Empty result: `{"results": []}` with status 200, never an error.
- Errors: 5xx, a transport error, a non-JSON body or a timeout are retried (`rag.retries` = 2, with backoff; timeout `rag.search_timeout_s` = 8 s). After that the task fails with `RAG_UNAVAILABLE`. 4xx is not retried (`RAGBadRequest`).
- Optional auth: `Authorization: Bearer $RAG_API_KEY` when `RAG_API_KEY` is set.
- Reconciliation (`wb/rag_client.py::reconcile`): a result that does not validate against the chunk format is dropped and counted (`stats['invalid']`); duplicate ids in one response keep the first; every chunk is added to the local store; an id seen earlier with different text keeps the first version and is counted (`stats['conflicts']`).
- In-process alternative: `rag.mode: python` with `rag.python_callable: "package.module:function"`, called as `fn(query, language, top_k)` and returning chunk dicts (sync or async).
- Latency target: p95 under 2 s for `top_k` ≤ 10.

Optional, if Team 2 offers it (Q7):

```
POST {RAG_PARSE_URL}             multipart/form-data, field "file"
200 OK  {"text": "<plain text of the document>"}
```

Team 1 always parses locally first (`pypdf` / `python-docx`), off the event loop. The Team 2 parser is used only when the local parse fails, for example a scanned PDF without a text layer. It is enabled by setting `RAG_PARSE_URL` (`wb/rag_client.py::HTTPDocumentParser`).

## 3. Known issues in the sample (follow-ups F1–F5)

- **F1** No French chunks yet; French and English questions find nothing in the sample.
- **F2** 98 of 238 chunks have words split by a space (`الماد ة`) and reversed parentheses. Team 1 repairs this for search only (`wb/textnorm.py`); citations built from `text_title` still show it.
- **F3** Every article is one chunk (`parts` = 1). Team 1 already orders split articles by `part`, then by the `-P<n>` / `-R<n>` suffix of the ID.
- **F4, F5** Search access and full corpus size: unknown.

## 4. Contract failure log

Record every failure of a nightly contract test (`pytest -m live tests/test_rag_contract.py`) here: date, what failed, who was told.

| Date | Failure | Reported to Team 2 |
| --- | --- | --- |
