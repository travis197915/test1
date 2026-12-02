"""The language model that reads the question. Optional: with LLM_PROVIDER unset the service works by rules alone.

Two wire formats are spoken, which covers nearly every hosted or in-house endpoint:
  anthropic  POST <base>/v1/messages            (Anthropic, or a gateway that speaks its API)
  openai     POST <base>/v1/chat/completions    (OpenAI, Azure OpenAI, vLLM, Ollama, most gateways)

The question text is sent to that endpoint and nowhere else. Nothing is sent when no provider is set.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

from . import settings


class Unavailable(RuntimeError):
    """The model is not configured, could not be reached, or did not return usable JSON."""


def configured() -> bool:
    return settings.LLM_PROVIDER in ("anthropic", "openai") and bool(settings.LLM_MODEL) and \
        bool(settings.LLM_API_KEY or settings.LLM_URL or settings.LLM_BASE_URL)


def describe() -> dict:
    """What /healthz reports. Never the key."""
    if not configured():
        return {"enabled": False}
    return {"enabled": True, "provider": settings.LLM_PROVIDER, "model": settings.LLM_MODEL}


def _request() -> tuple[str, dict]:
    headers = {"content-type": "application/json"}
    if settings.LLM_PROVIDER == "anthropic":
        url = settings.LLM_URL or f"{settings.LLM_BASE_URL or 'https://api.anthropic.com'}/v1/messages"
        headers["anthropic-version"] = "2023-06-01"
        key_header, key_value = "x-api-key", settings.LLM_API_KEY
    else:
        url = settings.LLM_URL or f"{settings.LLM_BASE_URL or 'https://api.openai.com'}/v1/chat/completions"
        key_header, key_value = "Authorization", f"Bearer {settings.LLM_API_KEY}"
    if settings.LLM_API_KEY_HEADER:                              # Azure OpenAI wants "api-key"
        key_header, key_value = settings.LLM_API_KEY_HEADER, settings.LLM_API_KEY
    if settings.LLM_API_KEY:
        headers[key_header] = key_value
    return url, headers


def _body(system: str, user: str) -> dict:
    body: dict = {"model": settings.LLM_MODEL, "max_tokens": settings.LLM_MAX_TOKENS}
    if settings.LLM_TEMPERATURE != "":
        body["temperature"] = float(settings.LLM_TEMPERATURE)
    if settings.LLM_PROVIDER == "anthropic":
        body |= {"system": system, "messages": [{"role": "user", "content": user}]}
    else:
        body |= {"messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    return body


def _text(reply: dict) -> str:
    if settings.LLM_PROVIDER == "anthropic":
        return "".join(b.get("text", "") for b in reply.get("content", []) if b.get("type") == "text")
    return reply["choices"][0]["message"]["content"] or ""


def ask_json(system: str, user: str) -> dict:
    """One question to the model; its reply parsed as a JSON object."""
    if not configured():
        raise Unavailable("no model is configured")
    url, headers = _request()
    data = json.dumps(_body(system, user)).encode()
    last = ""
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, data=data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=settings.LLM_TIMEOUT) as res:  # noqa: S310 - the URL is configuration
                text = _text(json.load(res))
            start, end = text.find("{"), text.rfind("}")
            if start < 0 or end <= start:
                raise ValueError("no JSON object in the reply")
            return json.loads(text[start:end + 1])
        except urllib.error.HTTPError as exc:
            last = f"HTTP {exc.code}"
            if exc.code not in (408, 409, 429, 500, 502, 503, 504, 529):
                break
        except (urllib.error.URLError, TimeoutError, ValueError, KeyError, IndexError) as exc:
            last = f"{type(exc).__name__}: {exc}"[:200]
        time.sleep(1.5 * (attempt + 1))
    raise Unavailable(last)
