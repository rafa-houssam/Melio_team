# Legal Workbench — Team 1 (agentic workflow)

One Executor agent, 5 request-agnostic tools over Team 2's chunks, citations built from chunk metadata, and a mandatory Judge approval gate.

## Setup

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
cp .env.example .env                                    # then fill in LLM_BASE_URL and LLM_API_KEY
pytest -q                                               # contract tests, < 1 s
python scripts/check_models.py                          # one call per model + a tool-calling probe
```

## Hour 1 checklist (day 1, 09:00–10:00, both developers)

- [ ] Repo created; this skeleton pushed to `main`; branch protection on
- [ ] `pip install -e ".[dev]"` and `pytest -q` pass on both machines
- [ ] `.env` filled; `python scripts/check_models.py` shows all three models answering and the Executor returning a tool call
- [ ] Questions in `docs/questions.md` sent (Q1–Q3 organizers, Q4–Q7 Team 2)
- [ ] `wb/contracts.py` read line by line together; any change agreed now
- [ ] Defaults recorded in `docs/decisions.md`

## Layout and owners

| File | Owner | Due |
| --- | --- | --- |
| `wb/contracts.py`, `config.yaml` | Both | Day 1, 10:00 (done) |
| `wb/llm.py`, `StubExecutor` in `wb/executor.py` | A | Day 1, 11:00 |
| `wb/chunks.py`, `wb/rag_client.py` (file mode), `ScriptedJudge` in `wb/judge.py` | B | Day 1, 11:00 |
| `wb/ingest.py`, `wb/gate.py`, `wb/output.py`, `wb/cli.py` | A | Day 1, 13:00 (S1) |
| `wb/tools.py`, `wb/citations.py`, `wb/validation.py` | B | Day 1, 13:00 (S1) |
| `wb/executor.py` (real), prompts `executor.md`, `revise.md` | A | Day 1, 17:30 |
| `wb/judge.py` (real), prompt `judge.md` | B | Day 1, 17:30 |
| `wb/runner.py`, output guardrail | A | Day 2, 12:00 |
| `wb/rag_client.py` (Team 2 real) | B | Day 2, 12:00 |

Every stub raises `NotImplementedError` with its due time.

## Rules

- `contracts.py` is shared: announce additions in chat; renames, removals and type changes need both developers.
- No request-type field or branch anywhere (`tests/test_contracts.py` checks the models).
- `answers.json` contains exactly `id`, `answer`, `refused`, `citations`, `passages`.
- Citations and passages are built from chunk metadata only, never from LLM text.
- Judge timeouts, errors and malformed verdicts never count as approval.
- Never commit `.env`.

## Data

- `data/chunks_ar.jsonl` — Team 2's sample: 238 Arabic chunks from JO 2026 issues 17 and 57. `Chunk` in `wb/contracts.py` reads their fields directly; `pytest` fails if their format changes.
- `dev/tasks_dev.json` — 11 starter dev tasks grounded in the sample corpus: questions in AR, FR and EN, document analysis, drafting, two unknown request shapes, one question the sample cannot answer (should be refused), an injection attempt, an invalid entry. `d01` points to `files/d01.pdf`, which does not exist yet: add a sample contract there, or keep it as the missing-attachment case.

## Run (once implemented)

```bash
python -m wb.cli tasks.json -o answers.json
```
