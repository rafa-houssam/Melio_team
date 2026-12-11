"""Deterministic checks before the Judge: evidence, language, schema.

Owner: Developer B.

Any issue here sends the candidate back to the same Executor session without a Judge call, and uses one
of the shared corrections. Checks are cheap, exact and never call a model.
"""

from __future__ import annotations

import re

from wb.contracts import EVIDENCE_REQUIRED, Chunk, ExecutorResult, Issue, IssueCategory, Task

_ARABIC = re.compile(r"[؀-ۿ]")
_LATIN = re.compile(r"[A-Za-zÀ-ÿ]")
_MIN_LETTERS_FOR_LANGUAGE = 25


def _issue(n: int, category: IssueCategory, where: str, problem: str, action: str) -> Issue:
    return Issue(issue_id=f"v{n}", category=category, where=where, problem=problem, required_action=action)


def validate(result: ExecutorResult, evidence: dict[str, Chunk], task: Task,
             units: dict[str, dict[str, str]] | None = None) -> list[Issue]:
    """v1 checks. `units` (from segment_text) is used by the v2 checks in validate_v2."""
    issues: list[Issue] = []

    def add(category: IssueCategory, where: str, problem: str, action: str) -> None:
        issues.append(_issue(len(issues) + 1, category, where, problem, action))

    if result.task_id != task.id:
        add("validation", "answer", f"result belongs to task {result.task_id}", "Answer this task only.")
    if not result.refused and not result.answer_text.strip():
        add("validation", "answer", "the answer is empty", "Write the answer, or refuse with a reason.")
    if result.refused and result.claims:
        add("validation", "answer", "a refusal must not carry claims", "Either answer with claims or refuse without.")
    for i, claim in enumerate(result.claims):
        where = f"claim:{i}"
        if claim.kind in EVIDENCE_REQUIRED and not claim.chunk_ids:
            add("unsupported_claim", where, f"a {claim.kind} claim cites no passage",
                "Cite the passage that states it, or remove the claim.")
        for cid in claim.chunk_ids:
            if cid not in evidence:
                add("validation", where, f"passage {cid} was not retrieved in this task",
                    "Cite only passages returned by a tool in this task.")
        if not claim.text.strip():
            add("validation", where, "empty claim", "Remove the empty claim.")
    if not result.refused and not any(c.chunk_ids for c in result.claims):
        add("unsupported_claim", "answer", "the answer cites no passage",
            "Support the answer with retrieved passages, or refuse if the corpus does not cover it.")
    problem = language_problem(result.answer_text, task.language)
    if problem:
        add("wrong_language", "answer", problem, f"Write the whole answer in the request language ({task.language}).")
    return issues


def language_problem(text: str, language: str) -> str | None:
    """None if the text is in `language`. Arabic citations inside a French or English answer are allowed."""
    if language == "ar":
        arabic, latin = len(_ARABIC.findall(text)), len(_LATIN.findall(text))
        if arabic + latin >= _MIN_LETTERS_FOR_LANGUAGE and arabic < latin:
            return "the request is in Arabic but the answer is mostly in Latin script"
        return None
    latin_only = _ARABIC.sub(" ", text)
    if len(_LATIN.findall(latin_only)) < _MIN_LETTERS_FOR_LANGUAGE:
        if len(_ARABIC.findall(text)) >= _MIN_LETTERS_FOR_LANGUAGE:
            return f"the request is in {language} but the answer is in Arabic"
        return None
    from wb.ingest import detect_language

    detected = detect_language(latin_only)
    if detected != language:
        return f"the request is in {language} but the answer reads as {detected}"
    return None
