"""OpenAI-compatible async LLM client: timeout, retries on 429/5xx/network only, JSON parsing into Pydantic.

Owner: Developer A.
"""

from __future__ import annotations

async def chat(model: str, messages: list[dict], *, tools: list[dict] | None = None,
               temperature: float = 0.0, max_tokens: int = 2048) -> dict:
    raise NotImplementedError  # day 1, 10:00-11:00 (A)
