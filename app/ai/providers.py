"""Approved chat endpoints only. Never log prompts, completions or HTTP bodies."""
import json
import logging
import re
import time
from dataclasses import dataclass, field
from threading import Lock

import httpx
from pydantic import ValidationError

from app.core.config import settings

log = logging.getLogger(__name__)
_lock = Lock()
_failures = {}


@dataclass(frozen=True)
class Route:
    name: str
    model: str
    url: str
    key: str = field(repr=False)


def routes(schema):
    profile = schema.__name__ in {"CandidateProfileSchema", "JobProfileSchema"}
    if settings.groq_api_key:
        yield Route("groq", settings.groq_profile_model if profile else settings.groq_model,
                    "https://api.groq.com/openai/v1/chat/completions", settings.groq_api_key)
    if settings.cloudflare_fallback_enabled:
        account = settings.cloudflare_account_id
        if settings.cloudflare_api_token and re.fullmatch(r"[a-fA-F0-9]{32}", account):
            yield Route("cloudflare", settings.cloudflare_model,
                        f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/v1/chat/completions",
                        settings.cloudflare_api_token)
        else:
            log.warning("Cloudflare fallback has incomplete configuration")


def cooling(route):
    with _lock:
        return _failures.get((route.name, route.model), (0, 0))[1] > time.monotonic()


def record(route, success, retry_after=0):
    key = (route.name, route.model)
    with _lock:
        if success:
            _failures.pop(key, None)
            return
        count = _failures.get(key, (0, 0))[0] + 1
        delay = max(retry_after, 45 if count >= 2 else 0)
        _failures[key] = (count, time.monotonic() + delay)


def request(route, system, prompt, schema, temperature, remaining):
    """Return validated output or None for a failed provider attempt."""
    started = time.monotonic()
    operation = schema.__name__
    timeout = {"CandidateProfileSchema": 20, "JobProfileSchema": 20,
               "AnswerEvaluationSchema": 20, "InterviewBlueprintSchema": 55}.get(operation, 35)
    payload = {
        "model": route.model,
        "messages": [
            {"role": "system", "content": system + "\nReturn one JSON object matching this schema. "
             "Do not include Markdown.\n" + json.dumps(schema.model_json_schema(), separators=(",", ":"))},
            {"role": "user", "content": prompt},
        ],
        "temperature": temperature,
        "response_format": {"type": "json_object"},
    }
    if route.name == "groq" and route.model.startswith("openai/gpt-oss-"):
        payload["reasoning_effort"] = "low"
        payload["include_reasoning"] = False

    status = "transport"
    tokens = None
    output = None
    retry_after = 0
    try:
        response = httpx.post(route.url, headers={"Authorization": "Bearer " + route.key},
                              json=payload, timeout=httpx.Timeout(min(timeout, remaining),
                                                                 connect=min(5, remaining)))
        status = response.status_code
        if status == 429:
            value = response.headers.get("retry-after", "")
            retry_after = min(300, int(value)) if value.isdecimal() and len(value) < 7 else 30
        if status == 200:
            data = response.json()
            usage = data.get("usage") or {}
            tokens = usage.get("total_tokens")
            parsed = schema.model_validate_json(data["choices"][0]["message"]["content"])
            if not parsed.model_fields_set:
                raise ValueError("Empty result")
            output = parsed
    except (httpx.TransportError, ValidationError, ValueError, KeyError, TypeError,
            IndexError, AttributeError) as exc:
        status = type(exc).__name__
    record(route, output is not None, retry_after)
    log.log(logging.INFO if output is not None else logging.WARNING,
            "AI provider=%s model=%s operation=%s status=%s latency_ms=%d total_tokens=%s",
            route.name, route.model, operation, status, (time.monotonic() - started) * 1000,
            tokens if isinstance(tokens, int) else "unknown")
    return output
