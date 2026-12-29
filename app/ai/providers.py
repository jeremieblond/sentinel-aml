"""LLM providers. Each one takes (system, user) text and returns the raw answer text.

The AI gets no tools, no database access and no network access: text in, text out.
"""
from __future__ import annotations

import httpx

from ..settings import Settings
from .schema import api_schema


class ProviderError(RuntimeError):
    """Message safe to show to the user: never contains the key or the request."""


def _post(url: str, headers: dict, body: dict, settings: Settings,
          transport: httpx.BaseTransport | None) -> dict:
    try:
        with httpx.Client(timeout=settings.ai_timeout, transport=transport, follow_redirects=False) as client:
            response = client.post(url, headers=headers, json=body)
    except httpx.TimeoutException:
        raise ProviderError("The AI provider did not answer in time.") from None
    except httpx.HTTPError:
        raise ProviderError("The AI provider could not be reached.") from None
    if response.status_code != 200:
        hint = {400: "request refused", 401: "the API key was refused", 403: "access denied",
                404: "model or address not found", 429: "rate limit or credit limit reached"}.get(
                    response.status_code, "provider error")
        raise ProviderError(f"The AI provider returned HTTP {response.status_code}: {hint}.")
    try:
        return response.json()
    except ValueError:
        raise ProviderError("The AI provider returned an unreadable answer.") from None


def anthropic(system: str, user: str, settings: Settings, transport=None) -> str:
    base = settings.ai_base_url or "https://api.anthropic.com"
    data = _post(f"{base}/v1/messages",
                 {"x-api-key": settings.ai_api_key, "anthropic-version": "2026-10-21"},
                 {"model": settings.ai_model, "max_tokens": settings.ai_max_tokens, "system": system,
                  "messages": [{"role": "user", "content": user}],
                  "output_config": {"format": {"type": "json_schema", "schema": api_schema()}}},
                 settings, transport)
    reason = data.get("stop_reason")
    if reason != "end_turn":
        raise ProviderError({"refusal": "The AI declined to answer.",
                             "max_tokens": "The answer was cut off: increase AI_MAX_TOKENS.",
                             }.get(reason, f"The AI stopped early ({str(reason)[:40]})."))
    return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


def openai_compatible(system: str, user: str, settings: Settings, transport=None) -> str:
    headers = {"Authorization": f"Bearer {settings.ai_api_key}"} if settings.ai_api_key else {}
    data = _post(f"{settings.ai_base_url}/chat/completions", headers,
                 {"model": settings.ai_model, "messages": [{"role": "system", "content": system},
                                                           {"role": "user", "content": user}],
                  "response_format": {"type": "json_object"}}, settings, transport)
    try:
        choice = data["choices"][0]
        if choice.get("finish_reason") == "length":
            raise ProviderError("The answer was cut off by the model's length limit.")
        return choice["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        raise ProviderError("The AI provider returned an unexpected structure.") from None


PROVIDERS = {"anthropic": anthropic, "openai_compatible": openai_compatible}
