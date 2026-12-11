"""Judge prompt and strict verdict parsing. Any failure raises JudgeError (never approval).

Owner: Developer B.

Iteration 1: ScriptedJudge, for testing the approval gate. The LLM Judge arrives in Iteration 3.
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Literal

from wb.contracts import Chunk, ExecutorResult, Issue, JudgeError, Task, Verdict

# Shorthand steps a script may use instead of a full Verdict.
Step = Literal["APPROVE", "REJECT", "ERROR", "TIMEOUT", "WRONG_HASH"]
ScriptItem = Step | Verdict | JudgeError


def rejection_issue(n: int = 1) -> Issue:
    return Issue(issue_id=f"scripted-{n}", category="unsupported_claim", where="claim:0",
                 problem="Scripted rejection.", required_action="Support the claim with a retrieved passage.")


@dataclass
class JudgeCall:
    task_id: str
    attempt: int
    result_hash: str
    evidence_ids: list[str]


@dataclass
class ScriptedJudge:
    """Returns a scripted sequence of verdicts / errors per task.

    script = {"q01": ["REJECT", "APPROVE"], "q02": ["TIMEOUT"]}
      APPROVE     APPROVED, bound to the hash it was given
      REJECT      REJECTED with one issue
      ERROR       raises JudgeError (provider error)
      TIMEOUT     raises JudgeError (timeout)
      WRONG_HASH  APPROVED but bound to another hash: the gate must refuse it
      a Verdict   returned as is; a JudgeError instance is raised as is

    A task with no steps left gets `default`. The default default is "ERROR": a script that runs
    out fails closed instead of approving by accident.
    """

    script: dict[str, list[ScriptItem]] = field(default_factory=dict)
    default: ScriptItem = "ERROR"
    calls: list[JudgeCall] = field(default_factory=list)
    _queues: dict[str, deque[ScriptItem]] = field(default_factory=lambda: defaultdict(deque), repr=False)

    def __post_init__(self) -> None:
        for task_id, steps in self.script.items():
            self._queues[task_id].extend(steps)

    async def evaluate(self, task: Task, result: ExecutorResult, result_hash: str,
                       evidence: list[Chunk]) -> Verdict:
        self.calls.append(JudgeCall(task.id, result.attempt, result_hash, [c.id for c in evidence]))
        queue = self._queues[task.id]
        step = queue.popleft() if queue else self.default
        if isinstance(step, JudgeError):
            raise step
        if isinstance(step, Verdict):
            return step
        if step == "APPROVE":
            return Verdict(decision="APPROVED", candidate_hash=result_hash)
        if step == "REJECT":
            n = sum(1 for c in self.calls if c.task_id == task.id)
            return Verdict(decision="REJECTED", candidate_hash=result_hash, issues=[rejection_issue(n)])
        if step == "WRONG_HASH":
            return Verdict(decision="APPROVED", candidate_hash="0" * 64 if result_hash != "0" * 64 else "1" * 64)
        if step == "TIMEOUT":
            raise JudgeError(f"scripted timeout for {task.id}")
        if step == "ERROR":
            raise JudgeError(f"scripted error for {task.id}")
        raise JudgeError(f"unknown script step {step!r} for {task.id}")

    def calls_for(self, task_id: str) -> list[JudgeCall]:
        return [c for c in self.calls if c.task_id == task_id]
