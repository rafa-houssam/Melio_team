# Tuning notes

Owner: Developer A. What to measure on the first runs with the real models and Team 2, and which knob to turn.
All knobs are in `config.yaml`; none needs a code change.

## How to measure

```
python -m wb.cli dev/tasks_dev.json -o answers.json --trace-dir runs/real1        # real mode, needs .env
python scripts/score.py answers.json --trace runs/real1/trace.jsonl                # quality
python scripts/profile_run.py dev/tasks_dev.json --trace runs/real1/trace.jsonl    # time and effort
```

`profile_run.py` prints p50 / p95 / max per input-size bucket, the mean tool calls / corrections per task, and
an estimate for `--expected-tasks` (default 300) at the configured concurrency, against `runner.cutoff_s`.

## Budget arithmetic

Wall time is about `tasks x mean task time / runner.concurrency`. With 300 tasks and the 2 520 s cutoff:

| concurrency | mean task time that still fits |
| --- | --- |
| 8 | 67 s |
| 12 | 100 s |
| 16 | 134 s |

A task costs roughly (1 planning call) + (steps x executor call) + (1 judge call) x (1 + corrections).

## Knobs, in the order to try them

1. **`runner.concurrency`** (8). Raise it first if the provider's rate limit allows. Watch for 429s in the logs: `LLMClient` retries them, but many retries mean the limit is reached.
2. **`executor.max_steps` / `max_tool_calls`** (6 / 10, raised automatically for long inputs by `wb/budget.py`). If `profile_run` shows mean tool calls well below the cap, leave it. If many traces end in `EXECUTOR_LIMIT`, raise both by 2.
3. **`gate.max_corrections`** (2). If score.py shows most corrections ending in approval, keep 2; if second corrections rarely succeed, set 1 to save time.
4. **`gate.cycle_timeout_s`** (240) and **`gate.judge_timeout_s`** (60). Set them to about 2x the observed p95 of a cycle / a judge call, so one stuck call cannot hold a slot for 4 minutes.
5. **`tools.assess_batch_size`** (6). Larger batches mean fewer calls on long documents, but more items skipped by the model (they come back as "not assessed"). Lower it if traces show skipped items.
6. **`rag.top_k`** (8) and **`gate.judge_max_passages`** (12). Lower them if the Judge prompt gets long (Judge latency grows with input).
7. **`rag.cache_size`** (512). Raise it for a large competition set; the hit rate is `CachedRAGClient.hits / (hits + misses)`.

## What the first real run must confirm

- The executor model returns OpenAI-format `tool_calls`. If it writes tool calls as text instead, every task ends in `EXECUTOR_FAILED`; switch `llm.executor_model` or add a text-tool-call parser.
- The judge model keeps to the JSON verdict shape. `JUDGE_ERROR` on more than a few tasks means it does not; lower `temperature_judge` or switch `llm.judge_model`.
- French and English questions retrieve something once Team 2's French corpus is available (follow-up F1).
