"""State machine + per-task Judge approval loop. Fails closed.

Owner: Developer A.
"""

from __future__ import annotations

from wb.contracts import Answer, Task, TaskError


async def process(task: Task) -> Answer | TaskError:
    raise NotImplementedError  # day 1, 11:00-13:00 (A)
