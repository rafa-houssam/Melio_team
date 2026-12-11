"""The Executor agent: plan -> bounded tool loop -> structured answer; revise() on the same session.

Owner: Developer A.
"""

from __future__ import annotations

from wb.contracts import ExecutorSession, Task


class StubExecutor:
    """Returns a fixed result. Ships by 11:00 on day 1 so B can test the gate and tools."""

    def open_session(self, task: Task) -> ExecutorSession:
        raise NotImplementedError  # day 1, 10:00-11:00 (A)
