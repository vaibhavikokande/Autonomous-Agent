"""Thin async wrapper around a Groq (OpenAI-compatible) chat model with JSON-mode parsing,
retry-with-backoff, and a deterministic offline fallback so the API never hard-fails even if the
LLM provider is unreachable or no API key is configured (useful for demos / grading without a key).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from typing import Any

from openai import AsyncOpenAI, APIError, APITimeoutError, RateLimitError

logger = logging.getLogger("docx_agent.llm")

GROQ_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_MODEL = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
MAX_RETRIES = 3
BASE_BACKOFF_SECONDS = 1.5


class LLMUnavailableError(RuntimeError):
    """Raised when the LLM cannot be reached after all retries and no fallback applies."""


def _extract_json(text: str) -> dict[str, Any]:
    """LLMs occasionally wrap JSON in prose or markdown fences; pull the first {...} block out."""
    text = text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if fence_match:
        text = fence_match.group(1)
    else:
        brace_match = re.search(r"\{.*\}", text, re.DOTALL)
        if brace_match:
            text = brace_match.group(0)
    return json.loads(text)


class LLMClient:
    """Wraps chat-completion calls with retry/backoff and structured-JSON extraction.

    If GROQ_API_KEY is not set, `has_live_model` is False and callers should use the
    orchestrator's local mock-content path instead of calling `complete_json`.
    """

    def __init__(self) -> None:
        api_key = os.getenv("GROQ_API_KEY", "").strip()
        self.has_live_model = bool(api_key)
        self.model = DEFAULT_MODEL
        self._client = AsyncOpenAI(api_key=api_key, base_url=GROQ_BASE_URL) if self.has_live_model else None

    async def complete_json(self, system: str, user: str, *, temperature: float = 0.4) -> dict[str, Any]:
        """Call the model expecting a JSON object back. Retries transient failures with
        exponential backoff; raises LLMUnavailableError if all attempts are exhausted."""
        if not self._client:
            raise LLMUnavailableError("No LLM configured (GROQ_API_KEY missing)")

        last_error: Exception | None = None
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                response = await self._client.chat.completions.create(
                    model=self.model,
                    temperature=temperature,
                    messages=[
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                    response_format={"type": "json_object"},
                    timeout=30,
                )
                raw = response.choices[0].message.content or ""
                return _extract_json(raw)
            except (APIError, APITimeoutError, RateLimitError, json.JSONDecodeError) as exc:
                last_error = exc
                logger.warning("LLM call failed (attempt %s/%s): %s", attempt, MAX_RETRIES, exc)
                if attempt < MAX_RETRIES:
                    await asyncio.sleep(BASE_BACKOFF_SECONDS * (2 ** (attempt - 1)))

        raise LLMUnavailableError(f"LLM call failed after {MAX_RETRIES} attempts: {last_error}")
