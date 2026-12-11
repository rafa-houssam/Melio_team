"""Concurrency, per-task deadlines, global cutoff, incremental write of answers.json.

Owner: Developer A.

Iteration 1: load -> process every task concurrently -> one answer per id, in input order -> atomic write.
Any exception in one task becomes that task's TaskError and never stops the others.
Deadlines, the global cutoff, checkpointing and --resume arrive in Iteration 6.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from wb.config import load_config
from wb.contracts import Answer, TaskError
from wb.executor import StubExecutor
from wb.gate import GateDeps, TaskTrace, process
from wb.ingest import LoadedEntry, load_entries
from wb.judge import ScriptedJudge
from wb.output import check_answers, error_to_answer, write_answers
from wb.rag_client import make_rag_client
from wb.trace import trace_record, write_traces

log = logging.getLogger(__name__)


@dataclass
class RunReport:
    answers: list[Answer]
    traces: dict[str, TaskTrace] = field(default_factory=dict)
    outcomes: Counter[str] = field(default_factory=Counter)   # COMPLETED / REFUSED / FAILED:<code> ...
    problems: list[str] = field(default_factory=list)          # from check_answers; [] means valid


def mock_deps(cfg: dict[str, Any]) -> GateDeps:
    """Iteration 1 wiring: StubExecutor over the configured chunks file + a ScriptedJudge that approves."""
    rag, store = make_rag_client(cfg)
    executor = StubExecutor(store, rag, max_tool_calls=cfg["executor"]["max_tool_calls"])
    return GateDeps(executor=executor, judge=ScriptedJudge(default="APPROVE"), cfg=cfg)


async def run_all(tasks_path: str, out_path: str, deps: GateDeps | None = None,
                  cfg: dict[str, Any] | None = None, trace_dir: str | Path | None = None) -> RunReport:
    cfg = cfg or load_config()
    deps = deps or mock_deps(cfg)
    entries = load_entries(tasks_path, cfg)
    semaphore = asyncio.Semaphore(cfg["runner"]["concurrency"])
    traces: dict[str, TaskTrace] = {}

    async def one(entry: LoadedEntry) -> Answer:
        if entry.error is not None:
            traces[entry.id] = TaskTrace(entry.id, error=entry.error.code)
            return error_to_answer(entry.error, entry.language)
        assert entry.task is not None
        trace = traces.setdefault(entry.id, TaskTrace(entry.id))
        async with semaphore:
            try:
                out = await process(entry.task, deps, trace)
            except Exception as exc:                       # one task never stops the run
                log.exception("task %s crashed", entry.id)
                trace.error = "EXECUTOR_FAILED"
                out = TaskError(id=entry.id, code="EXECUTOR_FAILED", message=f"{type(exc).__name__}: {exc}")
        return error_to_answer(out, entry.language) if isinstance(out, TaskError) else out

    answers = list(await asyncio.gather(*(one(e) for e in entries)))
    write_answers(out_path, answers)

    report = RunReport(answers=answers, traces=traces, problems=check_answers(answers, [e.id for e in entries]))
    for t in traces.values():
        if t.error:
            report.outcomes["REFUSED" if t.error == "SECURITY_REFUSAL" else f"FAILED:{t.error}"] += 1
        else:
            report.outcomes[t.states[-1].value if t.states else "UNKNOWN"] += 1
    if trace_dir is not None:
        sessions = getattr(deps.executor, "sessions", {})
        records = []
        for entry in entries:
            t = traces.get(entry.id, TaskTrace(entry.id))
            registry = getattr(sessions.get(entry.id), "registry", None)
            tools = [{"name": r.name, "ok": r.ok, "error": r.error} for r in getattr(registry, "log", [])]
            records.append(trace_record(t, {"language": entry.language, "tool_calls": tools}))
        write_traces(Path(trace_dir) / "trace.jsonl", records)
    log.info("wrote %d answers to %s", len(answers), Path(out_path))
    return report
