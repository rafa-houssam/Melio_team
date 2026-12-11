"""OpenAI-compatible async LLM client: timeout, retries on 429/5xx/network only, JSON parsing into Pydantic.

Owner: Developer A.

Everything that talks to a model takes a `ChatClient`. Tests pass a FakeLLM (tests/fakes.py); production
passes make_llm(cfg).

Credentials per role (executor / judge / fast): LLM_<ROLE>_BASE_URL and LLM_<ROLE>_API_KEY, each falling back
to the shared LLM_BASE_URL / LLM_API_KEY. So one key for everything works, and so does one key (or one
provider) per model. See .env.example.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path
from typing import Any, Protocol, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from wb.config import secret

T = TypeVar("T", bound=BaseModel)

Message = dict[str, Any]


class LLMError(Exception):
    """Base class. Never caught as success."""


class LLMUnavailable(LLMError):
    """Network error, timeout, 429 or 5xx after every retry, or a missing configuration."""


class LLMBadOutput(LLMError):
    """The model answered, but not in the shape we asked for."""


class ChatClient(Protocol):
    async def chat(self, model: str, messages: list[Message], *, tools: list[dict[str, Any]] | None = None,
                   temperature: float = 0.0, max_tokens: int = 2048, json_mode: bool = False) -> Message:
        """Returns the assistant message: {"role": "assistant", "content": str | None, "tool_calls": [...]}"""
        ...


class LLMClient:
    def __init__(self, base_url: str, api_key: str, *, timeout_s: float = 60, max_retries: int = 2,
                 transport: httpx.AsyncBaseTransport | None = None, backoff_s: float = 0.5) -> None:
        self.max_retries = max_retries
        self.backoff_s = backoff_s
        self._http = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=timeout_s, transport=transport,
                                       headers={"Authorization": f"Bearer {api_key}"})

    @classmethod
    def from_config(cls, config: dict[str, Any]) -> LLMClient:
        llm = config["llm"]
        try:
            base_url, key = secret(llm["base_url_env"]), secret(llm["api_key_env"])
        except RuntimeError as exc:
            raise LLMUnavailable(str(exc)) from exc
        return cls(base_url, key, timeout_s=llm["request_timeout_s"], max_retries=llm["max_retries"])

    async def aclose(self) -> None:
        await self._http.aclose()

    async def chat(self, model: str, messages: list[Message], *, tools: list[dict[str, Any]] | None = None,
                   temperature: float = 0.0, max_tokens: int = 2048, json_mode: bool = False) -> Message:
        body: dict[str, Any] = {"model": model, "messages": messages, "temperature": temperature,
                                "max_tokens": max_tokens}
        if tools:
            body["tools"] = tools
        if json_mode and not tools:
            body["response_format"] = {"type": "json_object"}
        last = "no attempt"
        for attempt in range(1 + self.max_retries):
            if attempt:
                await asyncio.sleep(self.backoff_s * 2 ** (attempt - 1))
            try:
                resp = await self._http.post("/chat/completions", json=body)
            except httpx.TransportError as exc:                        # network errors and timeouts
                last = f"{type(exc).__name__}: {exc}"
                continue
            if resp.status_code == 429 or resp.status_code >= 500:
                last = f"HTTP {resp.status_code}"
                continue
            if resp.status_code >= 400:
                raise LLMUnavailable(f"HTTP {resp.status_code}: {resp.text[:200]}")   # not transient
            try:
                message: Message = resp.json()["choices"][0]["message"]
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                raise LLMBadOutput(f"unexpected response shape: {resp.text[:200]}") from exc
            return message
        raise LLMUnavailable(f"{model}: {last} after {1 + self.max_retries} attempts")


# --------------------------------------------------------------------------- JSON helpers

_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def parse_json_object(text: str | None) -> dict[str, Any]:
    """The first JSON object in a model reply (bare, or inside a ```json fence). Raises LLMBadOutput."""
    if not text or not text.strip():
        raise LLMBadOutput("empty reply")
    candidates = [m.group(1) for m in _FENCE.finditer(text)] + [text]
    for cand in candidates:
        cand = cand.strip()
        start = cand.find("{")
        if start < 0:
            continue
        try:
            obj, _ = json.JSONDecoder().raw_decode(cand[start:])
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            return obj
    raise LLMBadOutput(f"no JSON object in reply: {text[:200]!r}")


async def chat_json(client: ChatClient, model: str, messages: list[Message], schema: type[T], *,
                    temperature: float = 0.0, max_tokens: int = 2048) -> T:
    """Ask for JSON and parse it into `schema`. Raises LLMBadOutput or LLMUnavailable."""
    reply = await client.chat(model, messages, temperature=temperature, max_tokens=max_tokens, json_mode=True)
    try:
        return schema.model_validate(parse_json_object(reply.get("content")))
    except ValidationError as exc:
        raise LLMBadOutput(f"reply does not match {schema.__name__}: {exc.errors()[:3]}") from exc


_PROMPTS = Path(__file__).resolve().parent / "prompts"
LANGUAGE_NAMES = {"ar": "Arabic", "fr": "French", "en": "English"}


def load_prompt(name: str) -> str:
    """Text of wb/prompts/<name>.md."""
    return (_PROMPTS / f"{name}.md").read_text(encoding="utf-8")


# --------------------------------------------------------------------------- one client per model role

ROLES = ("executor", "judge", "fast")


def _env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    return "" if value == "replace-me" else value


def role_credentials(cfg: dict[str, Any], role: str) -> tuple[str, str]:
    """(base_url, api_key) for a role: LLM_<ROLE>_* if set, else the shared variables named in config."""
    llm = cfg["llm"]
    prefix = f"LLM_{role.upper()}_"
    base_url = _env(prefix + "BASE_URL") or _env(llm["base_url_env"])
    key = _env(prefix + "API_KEY") or _env(llm["api_key_env"])
    missing = [n for n, v in ((f"{prefix}BASE_URL or {llm['base_url_env']}", base_url),
                              (f"{prefix}API_KEY or {llm['api_key_env']}", key)) if not v]
    if missing:
        raise LLMUnavailable(f"no credentials for the {role} model: set {' and '.join(missing)} (see .env.example)")
    if not base_url.startswith(("http://", "https://")):
        source = prefix + "BASE_URL" if _env(prefix + "BASE_URL") else llm["base_url_env"]
        hint = " It looks like a model name: model names go in config.yaml, not in .env." if "/" in base_url and \
            "." not in base_url.split("/")[0] else ""
        raise LLMUnavailable(f"{source}={base_url!r} is not a URL: use the provider's address, e.g. "
                             f"https://api.provider.example/v1.{hint}")
    return base_url, key


class LLMRouter:
    """A ChatClient that sends each call to the client holding the credentials of the model's role."""

    def __init__(self, by_model: dict[str, ChatClient], default: ChatClient) -> None:
        self.by_model, self.default = by_model, default

    async def chat(self, model: str, messages: list[Message], **kwargs: Any) -> Message:
        return await self.by_model.get(model, self.default).chat(model, messages, **kwargs)

    async def aclose(self) -> None:
        for client in {id(c): c for c in [*self.by_model.values(), self.default]}.values():
            close = getattr(client, "aclose", None)
            if close is not None:
                await close()


def make_llm(cfg: dict[str, Any], transport: httpx.AsyncBaseTransport | None = None) -> ChatClient:
    """One LLMClient per distinct (base_url, key) pair, routed by model name. Raises LLMUnavailable if any role
    has no credentials. A single LLMClient when every role shares the same credentials."""
    llm = cfg["llm"]
    clients: dict[tuple[str, str], LLMClient] = {}
    by_model: dict[str, ChatClient] = {}
    for role in ROLES:
        creds = role_credentials(cfg, role)
        if creds not in clients:
            clients[creds] = LLMClient(*creds, timeout_s=llm["request_timeout_s"], max_retries=llm["max_retries"],
                                       transport=transport)
        by_model.setdefault(llm[f"{role}_model"], clients[creds])
    if len(clients) == 1:
        return next(iter(clients.values()))
    return LLMRouter(by_model, default=by_model[llm["executor_model"]])
