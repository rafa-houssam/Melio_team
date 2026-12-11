"""LLMClient over a mocked HTTP transport, and JSON parsing of model replies."""

from __future__ import annotations

import httpx
import pytest
from pydantic import BaseModel

from wb.llm import LLMBadOutput, LLMClient, LLMUnavailable, chat_json, parse_json_object

from .fakes import FakeLLM


def _client(handler, retries: int = 2) -> LLMClient:
    return LLMClient("https://llm.test/v1", "k", max_retries=retries, backoff_s=0,
                     transport=httpx.MockTransport(handler))


def _ok(content: str = "hi") -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": content}}]})


async def test_success_sends_model_messages_and_key() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers["authorization"]
        seen["body"] = request.read().decode()
        seen["url"] = str(request.url)
        return _ok("salut")

    msg = await _client(handler).chat("m1", [{"role": "user", "content": "x"}], json_mode=True)
    assert msg["content"] == "salut"
    assert seen["auth"] == "Bearer k" and seen["url"] == "https://llm.test/v1/chat/completions"
    assert '"model":"m1"' in seen["body"].replace(" ", "") and "json_object" in seen["body"]


@pytest.mark.parametrize("failure", [httpx.Response(503), httpx.Response(429), httpx.ConnectError("down")])
async def test_transient_failures_are_retried(failure) -> None:
    attempts = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        if len(attempts) < 3:
            if isinstance(failure, Exception):
                raise failure
            return failure
        return _ok()

    assert (await _client(handler).chat("m", []))["content"] == "hi"
    assert len(attempts) == 3


async def test_retries_run_out() -> None:
    attempts = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        return httpx.Response(500)

    with pytest.raises(LLMUnavailable):
        await _client(handler, retries=1).chat("m", [])
    assert len(attempts) == 2


async def test_client_errors_are_not_retried() -> None:
    attempts = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        return httpx.Response(400, text="bad model")

    with pytest.raises(LLMUnavailable):
        await _client(handler).chat("m", [])
    assert len(attempts) == 1


async def test_bad_response_shape() -> None:
    with pytest.raises(LLMBadOutput):
        await _client(lambda r: httpx.Response(200, json={"oops": 1})).chat("m", [])


def test_from_config_without_secrets_is_unavailable(monkeypatch) -> None:
    monkeypatch.setenv("LLM_BASE_URL", "")
    monkeypatch.setenv("LLM_API_KEY", "")
    with pytest.raises(LLMUnavailable):
        LLMClient.from_config({"llm": {"base_url_env": "LLM_BASE_URL", "api_key_env": "LLM_API_KEY",
                                       "request_timeout_s": 1, "max_retries": 0}})


@pytest.mark.parametrize(("raw", "expected"), [
    ('{"a": 1}', {"a": 1}),
    ('Here you go:\n```json\n{"a": [1, 2]}\n```', {"a": [1, 2]}),
    ('noise {"a": "}"} trailing', {"a": "}"}),
])
def test_parse_json_object(raw, expected) -> None:
    assert parse_json_object(raw) == expected


@pytest.mark.parametrize("raw", [None, "", "no json here", "[1, 2]", '{"a": '])
def test_parse_json_object_rejects(raw) -> None:
    with pytest.raises(LLMBadOutput):
        parse_json_object(raw)


class _Shape(BaseModel):
    answer: int


async def test_chat_json_validates_the_shape() -> None:
    assert (await chat_json(FakeLLM(['{"answer": 4}']), "m", [], _Shape)).answer == 4
    with pytest.raises(LLMBadOutput):
        await chat_json(FakeLLM(['{"answer": "four"}']), "m", [], _Shape)
