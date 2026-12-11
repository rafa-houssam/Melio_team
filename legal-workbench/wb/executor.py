"""The Executor agent: plan -> bounded tool loop -> structured answer; revise() on the same session.

Owner: Developer A.

Iteration 1 ships StubExecutor only: no LLM. It makes one search through the real tool registry and
answers with the top passages, so the pipeline, the gate and the citation code run end to end.
The real Executor arrives in Iteration 3.
"""

from __future__ import annotations

import itertools
from typing import Any

from wb.chunks import FileChunkStore
from wb.contracts import Chunk, Claim, ExecutorResult, Feedback, Language, RAGClient, Task
from wb.tools import ToolContext, ToolRegistry

_ids = itertools.count(1)

_INTRO: dict[Language, str] = {
    "ar": "استنادا إلى النصوص التالية:",
    "fr": "Selon les textes suivants :",
    "en": "According to the following texts:",
}
_NOTHING: dict[Language, str] = {
    "ar": "لم يتم العثور على نص قانوني يجيب عن هذا الطلب.",
    "fr": "Aucun texte juridique répondant à cette demande n'a été trouvé.",
    "en": "No legal text answering this request was found.",
}


class StubSession:
    """One per task. Keeps its evidence across run() and every revise(), like the real session will."""

    def __init__(self, task: Task, store: FileChunkStore, rag: RAGClient, max_tool_calls: int,
                 passages: int = 2) -> None:
        self.session_id = f"stub-{next(_ids)}"
        self.task = task
        self.evidence: dict[str, Chunk] = {}
        self.registry = ToolRegistry(ToolContext(task=task, store=store, rag=rag, evidence=self.evidence),
                                     max_calls=max_tool_calls)
        self.passages = passages
        self.revisions: list[Feedback] = []
        self._chunk_ids: list[str] = []

    async def run(self) -> ExecutorResult:
        self.registry.new_attempt()
        payload: dict[str, Any] = await self.registry.call(
            "search_legal_corpus",
            {"query": self.task.request_text()[:1000] or self.task.id, "language": self.task.language,
             "top_k": self.passages},
        )
        self._chunk_ids = [r["chunk_id"] for r in payload.get("results", [])]
        return self._result(attempt=0)

    async def revise(self, previous: ExecutorResult, feedback: Feedback) -> ExecutorResult:
        """Same content, next attempt, every issue marked as addressed. Never a new search."""
        self.registry.new_attempt()
        self.revisions.append(feedback)
        return self._result(attempt=previous.attempt + 1, addressed=[i.issue_id for i in feedback.issues])

    def _result(self, attempt: int, addressed: list[str] | None = None) -> ExecutorResult:
        lang = self.task.language
        plan = [f"{name}: {value[:80]}" for name, value in self.task.fields.items()] or [self.task.id]
        if not self._chunk_ids:
            return ExecutorResult(task_id=self.task.id, attempt=attempt, plan=plan, answer_text=_NOTHING[lang],
                                  refused=True, addressed_issues=addressed or [], tool_calls=self.registry.calls)
        claims = []
        lines = [_INTRO[lang]]
        for cid in self._chunk_ids:
            chunk = self.evidence[cid]
            cit = chunk.citation()
            label = f"{cit.text}، {cit.article}" if cit.article else cit.text
            lines.append(f"- {label}")
            claims.append(Claim(text=label, kind="legal_rule", chunk_ids=[cid]))
        return ExecutorResult(task_id=self.task.id, attempt=attempt, plan=plan, answer_text="\n".join(lines),
                              claims=claims, addressed_issues=addressed or [], tool_calls=self.registry.calls)


class StubExecutor:
    """Returns a deterministic result built from one search. Lets B test the gate and tools without an LLM."""

    def __init__(self, store: FileChunkStore, rag: RAGClient, max_tool_calls: int = 10) -> None:
        self.store = store
        self.rag = rag
        self.max_tool_calls = max_tool_calls
        self.sessions: dict[str, StubSession] = {}

    def open_session(self, task: Task) -> StubSession:
        session = StubSession(task, self.store, self.rag, self.max_tool_calls)
        self.sessions[task.id] = session
        return session
