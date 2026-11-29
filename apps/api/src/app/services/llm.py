"""A language model, for the one feature that wants one: intake.

## Optional, like email

`settings.llm_enabled` is the whole switch. Without it, nothing asks a
model anything and intake sorts by similarity to existing tasks instead —
worse, but never broken.

## Any OpenAI-compatible endpoint

`POST {LLM_URL}/chat/completions` is spoken by OpenAI, Anthropic's
compatibility endpoint, OpenRouter, Ollama, vLLM and llama.cpp's server, so
one client covers a hosted model and one running on the same box — the same
reasoning `services/embeddings.py` applies to its own endpoint.

**JSON is asked for twice**: in the prompt, and with
`response_format: json_object`, which most servers honour and the rest
ignore. The answer is still parsed defensively (`extract_json`), because a
small local model will wrap perfectly good JSON in a sentence or a code
fence often enough to matter.

## Failure is a value, not an exception

`complete_json` returns `(data, None)` or `(None, reason)`. The caller has a
fallback for every case — a timeout, a 401, a model that answered prose — and
the reason is what the screen shows next to "sorted without AI", so a person
whose key expired finds out from the screen rather than from the logs.
"""

import json
import logging
import re

import httpx

from app.core.config import settings

logger = logging.getLogger("app.services.llm")

_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def available() -> bool:
    return settings.llm_enabled


def extract_json(text: str) -> dict | None:
    """The first JSON object in a model's answer, or None.

    Pure, so `test_intake_rules.py` can pin it. Tries the whole text, then a
    fenced block, then the widest `{...}` span — the three shapes a model's
    JSON actually arrives in.
    """
    text = (text or "").strip()
    candidates = [text]
    candidates += [m.group(1).strip() for m in _FENCE.finditer(text)]
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1])
    for candidate in candidates:
        try:
            value = json.loads(candidate)
        except (ValueError, TypeError):
            continue
        if isinstance(value, dict):
            return value
    return None


async def complete_json(system: str, user: str) -> tuple[dict | None, str | None]:
    """Ask once, at temperature 0, for a JSON object."""
    if not available():
        return None, "no language model is configured"
    url = settings.llm_url.rstrip("/") + "/chat/completions"
    headers = {}
    if settings.llm_api_key:
        headers["Authorization"] = f"Bearer {settings.llm_api_key}"
    payload = {
        "model": settings.llm_model,
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(settings.llm_timeout_seconds)) as c:
            response = await c.post(url, json=payload, headers=headers)
    except httpx.TimeoutException:
        logger.warning("the language model timed out")
        return None, "the language model took too long to answer"
    except httpx.HTTPError:
        logger.warning("the language model could not be reached", exc_info=True)
        return None, "the language model could not be reached"
    if response.status_code >= 400:
        logger.warning(
            "the language model answered %s: %s", response.status_code, response.text[:500]
        )
        return None, f"the language model answered HTTP {response.status_code}"
    try:
        content = response.json()["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        return None, "the language model's answer was not in the expected shape"
    data = extract_json(content)
    if data is None:
        logger.warning("the language model answered without JSON: %s", (content or "")[:500])
        return None, "the language model didn't answer in JSON"
    return data, None
