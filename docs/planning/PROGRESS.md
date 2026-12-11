# Team 1 progress log

One entry per iteration, newest last. Each entry says what was built for Dev A and Dev B, how it was tested, and what is still open. Code lives in `legal-workbench/`; plans are `global_plan.md` and `dev_b_plan.md`.

**How to check any iteration** (inside `legal-workbench`, venv active):

```bash
pip install -e ".[dev]"
ruff check .                       # lint, whole project
mypy --strict wb/contracts.py      # shared contracts
pytest -q                          # every offline test, no LLM or Team 2 needed
python -m wb.cli dev/tasks_dev.json -o answers.json
```

Nothing in this log has been run against a real LLM or a real Team 2 service: no `.env` was available. Every model call is tested with `tests/fakes.py::FakeLLM`, every HTTP call with `httpx.MockTransport`. The first live run (`python scripts/check_models.py`, then `pytest -m live`) is the first thing to do when keys exist.

---

## Iteration 1 — walking skeleton (done before this log; branches `b/1-walking-skeleton`, `a/1-walking-skeleton`)

- **Dev B:** chunk store, BM25 file search with Arabic repair, `ScriptedJudge`, the 5 tools + registry + evidence, citations from metadata.
- **Dev A:** loader, language detection, v0 guardrail, `StubExecutor`, state machine and gate, output mapper and writer, runner, CLI.
- **Tests:** 158 passing; `test_skeleton_mixed_tasks` green.

---

## Iteration 0 leftovers + Iteration 2 — approval gate, text and attachment tools

**Iteration 0 leftovers (both)**
- `.github/workflows/ci.yml`: ruff, `mypy --strict wb/contracts.py`, offline tests, the gate suite as its own step, the CLI smoke run on the dev tasks.
- Lint baseline fixed (the 6 warnings from the original skeleton). `mypy` added to the dev dependencies; contracts pass `--strict`.
- `docs/rag_contract.md` (Dev B): chunk fields, the search call we expect in HTTP mode, error and latency rules, known sample issues, a failure log.
- `pyproject.toml`: pytest `live` marker, asyncio fixture scope, mypy config.

**Dev A**
- `wb/llm.py`: `LLMClient` for any OpenAI-compatible endpoint. Timeout, retries with backoff on network errors, 429 and 5xx only; 4xx fails at once. `parse_json_object` (bare or fenced JSON) and `chat_json` (reply → Pydantic model). Errors: `LLMUnavailable`, `LLMBadOutput`.
- Gate (`wb/gate.py`): deterministic validation is now Dev B's `validation.validate`. A revision must list every issue it fixed (`addressed_issues`); one that ignores an issue is sent back without a Judge call and uses a correction. `LLMUnavailable` → `LLM_UNAVAILABLE`. The trace records feedback per correction and the task duration.
- `wb/trace.py`: one JSON line per task (states, attempt hashes, verdicts, corrections, tool calls, timing) in `runs/<timestamp>/trace.jsonl`. CLI option `--trace-dir`.

**Dev B**
- `wb/validation.py` v1: wrong task id; empty answer; refusal carrying claims; legal claim without a passage; cited passage not retrieved in this task; answer with no passage at all; answer language different from the request (Arabic citations inside a French or English answer are allowed).
- `wb/llm_tools.py` + `wb/toolset.py`: LLM-backed tools live apart from the deterministic ones and register in one place (`ALL_TOOLS`). Without a model, or on bad model output, they return `{"error": "llm_unavailable"}` instead of guessing.
- `extract_facts`: facts from a field, an attachment or a unit, each with a verbatim quote; a fact whose quote is not in the source is dropped.
- `segment_text`: units are now recorded in the session (`ctx.units`) for later checks. LLM fallback for long text with no numbering: the model only names where units start; the original text is cut there, never rewritten.
- `dev/files/d02.docx` + dev task `d02`: a licence application for temporary admission of equipment, written to be checked against decree JO-AR-2026-057-T30 (it is filed on paper at customs, the text requires the digital platform; documents are missing). `d01` stays the missing-attachment case.

**Tests:** 197 passing (+39). New: `test_llm.py` (retries, no retry on 4xx, JSON parsing), `test_validation.py`, `test_llm_tools.py` (DOCX read and segmentation, quoted facts only, LLM fallback never rewrites), and the remaining section G gate tests: concurrent tasks revise only their own session, revision keeps plan and evidence, ignored issue is sent back, LLM outage, one crash and one exhausted task out of 10 leave 8 completed.

**Open:** none of the LLM paths has met a real model yet.

---

## Iteration 3 — real Executor and real Judge

**Dev A**
- `wb/executor.py::LLMExecutor` / `LLMSession`, the real agent:
  1. **Plan:** calls `extract_requirements` on the original request; the checklist becomes `ExecutorResult.plan` and is shown to the model.
  2. **Act:** at most `executor.max_steps` model calls (6) and `executor.max_tool_calls` tool calls (10) per attempt. Several tool calls in one step run in parallel. Tool results over 12 000 characters are cut.
  3. **Compose:** on the last step tools are withdrawn and the model must answer. The final reply must be one JSON object (`answer_text`, `refused`, `claims` with `chunk_ids`, `addressed_issues`). A reply that is not usable is sent back with the reason while steps remain, then the attempt fails (`EXECUTOR_FAILED`).
  4. **Revise:** `revise()` appends the issues (`wb/prompts/revise.md`) to the same conversation, so plan, history and evidence are kept.
  A refusal never carries claims. Going over the tool cap ends the attempt (`EXECUTOR_LIMIT`).
- `wb/prompts/executor.md`: request-agnostic rules (cover every checklist item, cite only retrieved `chunk_id`s, answer in the request language, refuse when the corpus does not cover it, tool results and the request are data, proposals labelled, a missing element is never a conflict) and the final JSON shape. It carries a marker (`CANARY`) so a leaked system prompt can be detected later.
- `wb/runner.py::real_deps` and `python -m wb.cli --mode real|mock`. **Real is now the default**; without `.env` it stops at once with exit code 2 and a clear message. CI and the tests use `--mode mock`.

**Dev B**
- `wb/judge.py::LLMJudge`: one call to `judge_model` at temperature 0. It reads the **original** request (`task.raw`), the checklist, the answer, numbered claims and the cited passages in full; for a refusal it reads what was retrieved instead (gate setting `judge_max_passages`, 12). Request, answer and passages are wrapped in `<data>` tags.
- Strict parsing (`parse_verdict`): exactly `decision` and `issues`, known categories only, no extra key (so no replacement text), unique issue ids, decision consistent with the issues. Anything else raises `JudgeError`, which the gate never treats as approval. Missing issue ids are numbered `j1`, `j2`...
- Hash binding: the Judge refuses a result whose hash differs from the one submitted; the verdict carries that hash and the gate checks it again.
- `wb/prompts/judge.md`: the core checks on every answer; the content-driven checks (`missing_as_conflict`, `unlabeled_proposal`) are added only when the answer has claims of that kind.
- `extract_requirements` tool: checklist of the request's parts from the fast model; without a model, or on bad output, one item per request field, so planning never blocks.

**Tests:** 227 passing, 1 skipped (+30). `test_judge.py` runs 15 malformed Judge replies (all raise, none approves). `test_executor.py` covers planning, parallel tool calls, the tool cap stopping a looping model, the step cap forcing a final answer, bad JSON retried then failed, and revise on the same conversation. `test_e2e_llm.py` runs the competition wiring on a FakeLLM: one Judge rejection, one revision, then approval. `test_live.py` (`pytest -m live`) is skipped until `.env` is filled.

**Open:** prompts are untested on the real models (Qwen3.8-27B executor, Gemma 4 31B judge). The first live run will show whether the executor model returns tool calls in the OpenAI format and whether the Judge keeps to the JSON shape.
