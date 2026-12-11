"""Deterministic checks before the Judge: evidence, language, schema.

Owner: Developer B.
"""

from __future__ import annotations

from wb.contracts import Chunk, ExecutorResult, Issue, Task


def validate(result: ExecutorResult, evidence: dict[str, Chunk], task: Task) -> list[Issue]:
    raise NotImplementedError  # day 1, 11:00-13:00 (B)
