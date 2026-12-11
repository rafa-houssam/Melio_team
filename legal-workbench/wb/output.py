"""Map results / errors to the official Answer schema; output guardrail; atomic writer.

Owner: Developer A.
"""

from __future__ import annotations

from wb.contracts import Answer, Language, TaskError


def error_to_answer(err: TaskError, language: Language) -> Answer:
    raise NotImplementedError  # day 1, 11:00-13:00 (A)
