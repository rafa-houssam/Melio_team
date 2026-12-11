"""Load tasks.json, generic validation, attachment detection, language detection, input guardrail.

Owner: Developer A.
"""

from __future__ import annotations

from wb.contracts import Task, TaskError


def load_tasks(path: str) -> tuple[list[Task], list[TaskError]]:
    raise NotImplementedError  # day 1, 11:00-13:00 (A)


def input_guardrail_blocked(task: Task) -> bool:
    raise NotImplementedError  # day 1, 11:00-13:00 (A)
