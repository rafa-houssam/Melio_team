"""The legal workbench behind /api/workbench.

A request becomes a one-task file in a temporary folder, with the uploaded documents next to it, and goes
through wb.runner.run_all: the same pipeline as a competition run (guardrails, Executor, Judge, output
checks). The pipeline is loaded once, at startup.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

from mizan_api.followup import Condenser, Turn
from mizan_api.moderation import Classifier, DemoClassifier
from mizan_api.schemas import SourceCitation, WorkbenchAnswer
from mizan_api.settings import REPO

sys.path.insert(0, str(REPO / "legal-workbench"))

log = logging.getLogger(__name__)

DOCUMENT_TYPES = (".pdf", ".docx")
DEFAULT_CHECK = {"fr": "Vérifiez ce document au regard de la législation algérienne.",
                 "ar": "تحقق من مطابقة هذه الوثيقة للتشريع الجزائري."}
_PASSAGE = re.compile(r"^(JO-(FR|AR)-(\d{4})-(\d{3})-T\d+)(?:-(.+?))?(?:-P\d+)?$")
_MARK = re.compile(r"\[\[(JO-[A-Z]{2}-[^\]\s]+)\]\]")            # [[chunk_id]] in a chat answer
_SPACE_BEFORE = re.compile(r"[ \t]+(?=[.,](?:\s|$))")                    # left by a mark before "." or ","
_REPEAT = re.compile(r"(\[\[(\d+)\]\])(?:\s*\[\[\2\]\])+")                  # the same source twice in a row


class NotReady(Exception):
    pass


class Workbench:
    def __init__(self, mode: str, config_path: Path) -> None:
        self.mode, self.config_path = mode, config_path
        self.cfg: dict[str, Any] | None = None
        self.deps: Any = None
        self.condenser: Condenser | None = None       # follow-ups; None in mock mode (asked as they come)
        self.classifier: Any = None                   # moderation: the fast model, or a demo rule in mock mode
        self.error: str | None = None

    @property
    def ready(self) -> bool:
        return self.deps is not None

    async def start(self) -> None:
        """Loads the pipeline (the real one reads the collection: about 30 s). A failure is kept, not raised."""
        try:
            from wb.config import load_config
            from wb.runner import mock_deps, real_deps

            self.cfg = load_config(str(self.config_path))
            self.cfg["executor"]["answer_format"] = "markdown"     # the chat: formatted answers with source marks
            self.deps = (mock_deps(self.cfg) if self.mode == "mock"
                         else await asyncio.to_thread(real_deps, self.cfg))
            if self.mode != "mock":
                from wb.llm import make_llm

                llm = make_llm(self.cfg)
                self.condenser = Condenser(llm, self.cfg["llm"]["fast_model"])
                self.classifier = Classifier(llm, self.cfg["llm"]["fast_model"])
            else:
                self.classifier = DemoClassifier()
            log.info("workbench ready (%s)", self.mode)
        except Exception as exc:                        # the API still serves accounts without it
            self.error = f"{type(exc).__name__}: {exc}"
            log.exception("workbench failed to start")

    async def ask(self, question: str, files: list[tuple[str, bytes]], lang: str,
                  history: list[Turn] | None = None) -> WorkbenchAnswer:
        """One chat message. With `history` (the earlier turns), a follow-up is first made standalone."""
        if not self.ready:
            raise NotReady(self.error or "the workbench is still loading")
        from wb.runner import run_all

        asked = question
        if history and self.condenser is not None:
            asked = await self.condenser.standalone(question, history)

        with tempfile.TemporaryDirectory(prefix="mizan-") as tmp:
            folder = Path(tmp)
            names = []
            for i, (name, data) in enumerate(files, start=1):
                stored = f"document{i}{Path(name).suffix.lower()}"     # never the client's file name
                (folder / stored).write_bytes(data)
                names.append(stored)
            entry: dict[str, Any] = {"id": "web"}
            if names:
                entry["instruction"] = asked or DEFAULT_CHECK.get(lang, DEFAULT_CHECK["fr"])
                entry["document"] = names[0] if len(names) == 1 else names
            else:
                entry["question"] = asked
            (folder / "tasks.json").write_text(json.dumps([entry], ensure_ascii=False), encoding="utf-8")
            await run_all(str(folder / "tasks.json"), str(folder / "answers.json"), deps=self.deps, cfg=self.cfg)
            answer = json.loads((folder / "answers.json").read_text(encoding="utf-8"))[0]
        out = with_sources(answer, getattr(self.deps.executor, "store", None))
        out.asked = asked if asked != question else None
        return out


def is_security_refusal(answer: WorkbenchAnswer) -> bool:
    """The pipeline refused the request as an attempt to manipulate it (its fixed SECURITY_REFUSAL text)."""
    if not answer.refused:
        return False
    from wb.output import refusal_text

    return answer.answer in (refusal_text("SECURITY_REFUSAL", "fr"), refusal_text("SECURITY_REFUSAL", "ar"))


def pdf_url(passage_id: str) -> str | None:
    """The Journal Officiel issue a passage comes from, on joradp.dz."""
    m = _PASSAGE.match(passage_id)
    if not m:
        return None
    lang, year, number = m.group(2), m.group(3), m.group(4)
    folder, letter = ("jo-francais", "F") if lang == "FR" else ("jo-arabe", "A")
    return f"https://www.joradp.dz/FTP/{folder}/{year}/{letter}{year}{number}.pdf"


def with_sources(answer: dict[str, Any], store: Any = None) -> WorkbenchAnswer:
    """Pairs each citation with its passages, for the source viewer: the PDF of the issue, the page where the
    passage starts, and the passage text to highlight (from the chunk store, when there is one).

    Citations are built from the passages in order, one per text and article (wb.citations), so the units
    of the passages, in order, line up with them; when they do not, citations are returned without links."""
    units: dict[tuple[str, str], list[str]] = {}
    for pid in answer["passages"]:
        m = _PASSAGE.match(pid)
        if m:
            units.setdefault((m.group(1), m.group(5) or ""), []).append(pid)
    groups = list(units.values())
    linked = len(groups) == len(answer["citations"])
    number = {key: i + 1 for i, key in enumerate(units)} if linked else {}
    citations = []
    for i, c in enumerate(answer["citations"]):
        ids = groups[i] if linked else []
        chunks = [ch for ch in (store.get(pid) for pid in ids) if ch is not None] if store is not None else []
        citations.append(SourceCitation(
            **c, passage_id=ids[0] if ids else None, page_url=pdf_url(ids[0]) if ids else None,
            page=chunks[0].pages[0] if chunks and chunks[0].pages else None,
            jo=issue_label(chunks[0]) if chunks else None,
            highlight=[ch.text for ch in chunks]))
    return WorkbenchAnswer(answer=link_marks(answer["answer"], number), refused=answer["refused"],
                           citations=citations, passages=answer["passages"])


def issue_label(chunk: Any) -> str:
    """The Journal Officiel issue of a passage, in its language: "JORA n° 18 · 15 mars 2026"."""
    from mizan_api.export import long_date

    lang = "ar" if chunk.lang == "ar" else "fr"
    when = long_date(chunk.issue_date, lang, time=False) if chunk.issue_date else str(chunk.issue_year)
    return (f"الجريدة الرسمية العدد {chunk.issue_no} · {when}" if lang == "ar"
            else f"JORA n° {chunk.issue_no} · {when}")


def link_marks(text: str, number: dict[tuple[str, str], int]) -> str:
    """The Executor's [[chunk_id]] marks become [[n]], n the 1-based citation of that passage, which the page
    shows as a link to the source; a mark for a passage not among the citations is removed."""
    def one(m: re.Match[str]) -> str:
        p = _PASSAGE.match(m.group(1))
        n = number.get((p.group(1), p.group(5) or "")) if p else None
        return f"[[{n}]]" if n else ""
    return _SPACE_BEFORE.sub("", _REPEAT.sub(r"\1", _MARK.sub(one, text)))
