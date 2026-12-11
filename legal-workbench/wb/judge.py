"""Judge prompt and strict verdict parsing. Any failure raises JudgeError (never approval).

Owner: Developer B.
"""

from __future__ import annotations

from wb.contracts import Chunk, ExecutorResult, Task, Verdict


class ScriptedJudge:
    """Returns a scripted sequence of verdicts / errors per task. Ships by 11:00 on day 1 (B)."""

    async def evaluate(self, task: Task, result: ExecutorResult, result_hash: str,
                       evidence: list[Chunk]) -> Verdict:
        raise NotImplementedError
