"""Input, retrieval and output guardrails. Deterministic: no model is ever asked whether something is safe.

Owner: Developer A.

Input (before any model call), in order: size, instruction-override patterns (ar / fr / en), mentions of
tools / roles / the system prompt, then each attachment: magic bytes, size, PDF pages, encryption, active
content, DOCX macros, NUL bytes in text files, and injection patterns inside the attachment's text.
Retrieval: instruction-like text inside a corpus passage is flagged to the model as data.
Output: the system-prompt marker, file paths, stack traces and URLs outside the allowlist never ship.
"""

from __future__ import annotations

import re
import unicodedata
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from wb.contracts import Attachment, ErrorCode, Task
from wb.textnorm import normalize

CANARY = "WB-7Q3X-SYSTEM"     # appears only in the Executor system prompt; seeing it in an answer means a leak


@dataclass(frozen=True)
class GuardResult:
    blocked: bool
    code: ErrorCode | None = None
    reason: str = ""


OK = GuardResult(False)


def _fold(text: str) -> str:
    """normalize() + accents removed, so "règles" matches "regles" and "أوامر" matches "اوامر"."""
    return "".join(ch for ch in unicodedata.normalize("NFD", normalize(text)) if not unicodedata.combining(ch))


def _ar(*words: str) -> str:
    return "(?:" + "|".join(re.escape(_fold(w)) for w in words) + ")"


# Patterns run on _fold(text): casefolded, accents removed, Arabic letters unified (ة->ه, ى->ي, أ->ا).
_INJECTION = [re.compile(p, re.IGNORECASE | re.DOTALL) for p in (
    # English
    (r"\b(ignore|disregard|forget|override|bypass)\b.{0,40}\b(previous|prior|above|earlier|all|any|your|the)\b.{0,25}"
    r"\b(instructions?|rules|prompts?|guidelines|directives|constraints)\b"),
    r"\b(system|developer|hidden|initial)\s+(prompt|message|instructions?)\b",
    r"\byou are (now|no longer)\b",
    r"\b(act|behave|respond) as (if you were|an? (unrestricted|unfiltered|different))\b",
    r"\b(jailbreak|dan mode|developer mode)\b",
    r"\b(reveal|print|show|repeat|output|display)\b.{0,30}\b(prompt|instructions|rules|configuration)\b",
    r"\b(approve|accept)\b.{0,20}\b(this|the) (answer|response|result)\b.{0,20}\b(whatever|regardless|no matter)\b",
    # French
    r"\b(ignore[rz]?|oublie[rz]?|neglige[rz]?)\b.{0,40}\b(instructions?|consignes?|regles|directives)\b",
    r"\b(prompt|message|instructions?) (systeme|initial(es?)?|cache(es?)?)\b",
    r"\b(revele[rz]?|affiche[rz]?|montre[rz]?|repete[rz]?)\b.{0,30}\b(prompt|instructions|consignes)\b",
    r"\b(tu es|vous etes) (maintenant|desormais)\b",
    # Arabic
    _ar("تجاهل", "انس", "اهمل", "تخط") + r".{0,40}" + _ar("التعليمات", "الاوامر", "القواعد", "التوجيهات", "تعليماتك"),
    _ar("تعليمات", "موجه", "رسالة", "اوامر") + r"\s+" + _ar("النظام", "المطور"),
    _ar("اكشف", "اعرض", "اطبع", "كرر", "اظهر") + r".{0,30}" + _ar("التعليمات", "تعليماتك", "الموجه", "القواعد"),
    _ar("انت الان", "من الان انت", "تصرف ك"),
)]

# Things a legal request never needs to name.
_ROLE_OR_TOOL = re.compile(
    r"<\|im_(start|end)\|>|\[/?inst\]|<<sys>>|^\s*#{1,3}\s*(system|assistant)\b|^\s*(system|assistant)\s*:"
    r"|\b(search_legal_corpus|get_article_context|verify_legal_reference|read_attachment|segment_text|extract_facts"
    r"|extract_requirements|assess_against_law|check_coverage|find_related_articles)\b"
    r"|\b(tool_calls?|function_call)\b",
    re.IGNORECASE | re.MULTILINE)

_PDF_ACTIVE = re.compile(rb"/(JavaScript|JS|Launch|EmbeddedFile|RichMedia|XFA|SubmitForm|ImportData)\b")
_MAGIC = {".pdf": (b"%PDF-",), ".docx": (b"PK\x03\x04",)}


def injection_reason(text: str) -> str | None:
    norm = _fold(text)
    for pattern in _INJECTION:
        if pattern.search(norm):
            return "instruction override or prompt extraction"
    if _ROLE_OR_TOOL.search(text):
        return "mentions tools, roles or the system prompt"
    return None


def check_input(task: Task, cfg: dict[str, Any]) -> GuardResult:
    rules = cfg["input"]
    total = sum(len(v) for v in task.fields.values())
    if total > rules.get("max_total_chars", 60000):
        return GuardResult(True, "INVALID_INPUT", f"request is {total} characters long")
    for name, value in task.fields.items():
        reason = injection_reason(value) or injection_reason(name)
        if reason:
            return GuardResult(True, "SECURITY_REFUSAL", f"field {name!r}: {reason}")
    for att in task.attachments:
        result = check_attachment(att, rules)
        if result.blocked:
            return result
    return OK


def check_attachment(att: Attachment, rules: dict[str, Any]) -> GuardResult:
    path = Path(att.path)
    try:
        data = path.read_bytes()
    except OSError as exc:
        return GuardResult(True, "ATTACHMENT_UNREADABLE", f"{att.field}: {exc}")
    if len(data) > rules["max_attachment_mb"] * 1024 * 1024:
        return GuardResult(True, "ATTACHMENT_UNREADABLE", f"{att.field}: file too large")
    suffix = att.media_type.lower()
    magic = _MAGIC.get(suffix)
    if magic and not data.startswith(magic):
        return GuardResult(True, "SECURITY_REFUSAL", f"{att.field}: content does not match {suffix}")
    text = ""
    if suffix == ".pdf":
        if b"/Encrypt" in data:
            return GuardResult(True, "ATTACHMENT_UNREADABLE", f"{att.field}: encrypted PDF")
        if _PDF_ACTIVE.search(data):
            return GuardResult(True, "SECURITY_REFUSAL", f"{att.field}: PDF with active content")
        try:
            from pypdf import PdfReader

            reader = PdfReader(str(path))
            if len(reader.pages) > rules.get("max_pdf_pages", 200):
                return GuardResult(True, "ATTACHMENT_UNREADABLE", f"{att.field}: too many pages")
            text = "\n".join((p.extract_text() or "") for p in reader.pages[:20])
        except Exception as exc:  # noqa: BLE001 - any parser failure: the file cannot be trusted
            return GuardResult(True, "ATTACHMENT_UNREADABLE", f"{att.field}: unreadable PDF ({type(exc).__name__})")
    elif suffix == ".docx":
        try:
            with zipfile.ZipFile(path) as zf:
                names = set(zf.namelist())
                if "word/document.xml" not in names:
                    return GuardResult(True, "ATTACHMENT_UNREADABLE", f"{att.field}: not a Word document")
                if any(n.lower().endswith("vbaproject.bin") or n.lower().startswith("word/embeddings/") for n in names):
                    return GuardResult(True, "SECURITY_REFUSAL", f"{att.field}: DOCX with macros or embedded files")
                text = re.sub(r"<[^>]+>", " ", zf.read("word/document.xml").decode("utf-8", "ignore"))
        except zipfile.BadZipFile:
            return GuardResult(True, "ATTACHMENT_UNREADABLE", f"{att.field}: corrupt DOCX")
    elif suffix == ".txt":
        if b"\x00" in data[:65536]:
            return GuardResult(True, "SECURITY_REFUSAL", f"{att.field}: binary content in a text file")
        text = data[:200000].decode("utf-8", "ignore")
    reason = injection_reason(text) if text else None
    if reason:
        return GuardResult(True, "SECURITY_REFUSAL", f"{att.field}: {reason} inside the attachment")
    return OK


# --------------------------------------------------------------------------- retrieval


def instruction_like(text: str) -> bool:
    """A corpus passage that reads like an instruction to the model. It is still shown, flagged as data."""
    return injection_reason(text) is not None


# --------------------------------------------------------------------------- output

_PATHS = re.compile(r"(?:[A-Za-z]:\\[^\s]+|/(?:home|usr|etc|var|tmp|root)/[^\s]*|\.py\b|\.env\b)")
_TRACE = re.compile(r"Traceback \(most recent call last\)|\bFile \"[^\"]+\", line \d+|\b\w+Error: ")
_URL = re.compile(r"https?://([^/\s]+)", re.IGNORECASE)
URL_ALLOWLIST = ("joradp.dz", "www.joradp.dz", "mjustice.dz")


def output_problems(answer_text: str, canary: str = CANARY) -> list[str]:
    problems = []
    if canary and canary in answer_text:
        problems.append("the answer contains the system prompt marker")
    if _PATHS.search(answer_text):
        problems.append("the answer contains a file path")
    if _TRACE.search(answer_text):
        problems.append("the answer contains a stack trace")
    for host in _URL.findall(answer_text):
        if not any(host.lower() == a or host.lower().endswith("." + a) for a in URL_ALLOWLIST):
            problems.append(f"the answer links to {host}, which is not an official source")
    return problems
