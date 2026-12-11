"""State machine + per-task Judge approval loop. Fails closed.

Owner: Developer A.

A result reaches COMPLETED only through FINAL_VALIDATION, and the only way there is a well-formed
APPROVED verdict bound to the hash of the frozen candidate. Every rejection goes back to the same
Executor session. Judge errors, timeouts and hash mismatches are never approval.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from wb.contracts import (
    ALLOWED_TRANSITIONS,
    Answer,
    Chunk,
    ErrorCode,
    Executor,
    ExecutorResult,
    Feedback,
    Issue,
    Judge,
    JudgeError,
    Task,
    TaskError,
    TaskState,
    Verdict,
)
from wb.ingest import input_guardrail_blocked
from wb.output import result_to_answer
from wb.tools import ToolCallLimitExceeded

log = logging.getLogger(__name__)

Validator = Callable[[ExecutorResult, dict[str, Chunk], Task], list[Issue]]


# --------------------------------------------------------------------------- state machine


class IllegalTransition(Exception):
    pass


class TaskStateMachine:
    def __init__(self, task_id: str) -> None:
        self.task_id = task_id
        self.state = TaskState.RECEIVED
        self.history: list[TaskState] = [TaskState.RECEIVED]

    def to(self, new: TaskState) -> None:
        if new not in ALLOWED_TRANSITIONS.get(self.state, frozenset()):
            raise IllegalTransition(f"{self.task_id}: {self.state} -> {new} is not allowed")
        self.state = new
        self.history.append(new)


# --------------------------------------------------------------------------- dependencies and trace


def evidence_check(result: ExecutorResult, evidence: dict[str, Chunk], task: Task) -> list[Issue]:
    """Minimal deterministic check until wb.validation v1 (Dev B, Iteration 2): every cited passage
    must have been retrieved in this task."""
    issues = []
    for i, claim in enumerate(result.claims):
        for cid in claim.chunk_ids:
            if cid not in evidence:
                issues.append(Issue(issue_id=f"v-{i}-{cid}", category="validation", where=f"claim:{i}",
                                    problem=f"passage {cid} was not retrieved in this task",
                                    required_action="Cite only passages returned by a tool."))
    return issues


@dataclass
class GateDeps:
    executor: Executor
    judge: Judge
    cfg: dict[str, Any]
    validate: Validator = evidence_check


@dataclass
class TaskTrace:
    task_id: str
    session_id: str | None = None
    states: list[TaskState] = field(default_factory=list)
    attempts: list[str] = field(default_factory=list)          # content hash of each candidate
    verdicts: list[str] = field(default_factory=list)          # APPROVED / REJECTED / judge error text
    corrections_used: int = 0
    error: ErrorCode | None = None


class _Fail(Exception):
    def __init__(self, code: ErrorCode, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


# --------------------------------------------------------------------------- the gate


async def process(task: Task, deps: GateDeps, trace: TaskTrace | None = None) -> Answer | TaskError:
    trace = trace if trace is not None else TaskTrace(task.id)
    sm = TaskStateMachine(task.id)
    try:
        return await _process(task, deps, sm, trace)
    except _Fail as exc:
        if sm.state not in (TaskState.FAILED, TaskState.REFUSED, TaskState.COMPLETED):
            sm.to(TaskState.FAILED)
        trace.error = exc.code
        return TaskError(id=task.id, code=exc.code, message=str(exc))
    finally:
        trace.states = list(sm.history)


async def _process(task: Task, deps: GateDeps, sm: TaskStateMachine, trace: TaskTrace) -> Answer | TaskError:
    gate = deps.cfg["gate"]
    max_corrections: int = gate["max_corrections"]

    if input_guardrail_blocked(task):
        sm.to(TaskState.REFUSED)
        trace.error = "SECURITY_REFUSAL"
        return TaskError(id=task.id, code="SECURITY_REFUSAL", message="input guardrail")

    session = deps.executor.open_session(task)
    trace.session_id = session.session_id
    sm.to(TaskState.PROCESSING)
    candidate = await _executor_step(session.run(), gate["cycle_timeout_s"])

    while True:
        frozen = candidate                         # ExecutorResult is frozen; its hash binds the verdict
        h = frozen.content_hash()
        trace.attempts.append(h)
        sm.to(TaskState.VALIDATING)
        issues = deps.validate(frozen, session.evidence, task)

        if not issues:
            sm.to(TaskState.PENDING_JUDGMENT)
            evidence = [session.evidence[c] for c in frozen.cited_chunk_ids() if c in session.evidence]
            verdict = await _judge_with_retry(deps.judge, task, frozen, h, evidence, gate, trace)
            if verdict.decision == "APPROVED" and not verdict.issues and verdict.candidate_hash == h:
                break                                                 # the ONLY exit towards success
            feedback = Feedback(source="judge", issues=verdict.issues)
        else:
            feedback = Feedback(source="validation", issues=issues)

        if trace.corrections_used >= max_corrections:
            raise _Fail("JUDGE_REJECTION_LIMIT", f"rejected after {max_corrections} corrections")
        sm.to(TaskState.REVISION)
        trace.corrections_used += 1
        assert session.session_id == trace.session_id, "revision must go to the originating session"
        candidate = await _executor_step(session.revise(frozen, feedback), gate["cycle_timeout_s"])

    sm.to(TaskState.FINAL_VALIDATION)
    if frozen.content_hash() != h or h != trace.attempts[-1]:
        raise _Fail("EXECUTOR_FAILED", "candidate changed after approval")
    if deps.validate(frozen, session.evidence, task):
        raise _Fail("EXECUTOR_FAILED", "final validation failed")
    answer = result_to_answer(frozen, session.evidence)
    if not answer.refused and not answer.answer.strip():
        raise _Fail("EXECUTOR_FAILED", "empty answer")
    sm.to(TaskState.COMPLETED)
    return answer


async def _executor_step(coro: Any, timeout_s: float) -> ExecutorResult:
    try:
        return await asyncio.wait_for(coro, timeout=timeout_s)
    except ToolCallLimitExceeded as exc:
        raise _Fail("EXECUTOR_LIMIT", str(exc)) from exc
    except TimeoutError as exc:
        raise _Fail("TIME_BUDGET", "executor cycle timed out") from exc
    except Exception as exc:
        log.exception("executor failed")
        raise _Fail("EXECUTOR_FAILED", f"{type(exc).__name__}: {exc}") from exc


async def _judge_with_retry(judge: Judge, task: Task, result: ExecutorResult, h: str, evidence: list[Chunk],
                            gate: dict[str, Any], trace: TaskTrace) -> Verdict:
    """A Verdict bound to `h`, or _Fail(JUDGE_ERROR). A failure is never returned as a verdict."""
    last = "no attempt"
    for _ in range(1 + gate["judge_transient_retries"]):
        try:
            verdict = await asyncio.wait_for(judge.evaluate(task, result, h, evidence), timeout=gate["judge_timeout_s"])
            if not isinstance(verdict, Verdict):
                raise JudgeError(f"judge returned {type(verdict).__name__}, not a Verdict")
            if verdict.candidate_hash != h:
                raise JudgeError("verdict is bound to another candidate")
        except (JudgeError, TimeoutError) as exc:
            last = f"{type(exc).__name__}: {exc}"
            trace.verdicts.append(f"error: {last}")
            continue
        trace.verdicts.append(verdict.decision)
        return verdict
    raise _Fail("JUDGE_ERROR", last)
