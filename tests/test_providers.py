import logging
from unittest.mock import Mock

import httpx
import pytest

from app.ai import llm, providers
from app.ai.schemas import CandidateProfileSchema, InterviewBlueprintSchema, JobProfileSchema
from app.core.config import settings


@pytest.fixture
def chat(monkeypatch):
    monkeypatch.setattr(settings, "ai_provider", "groq")
    monkeypatch.setattr(settings, "groq_api_key", "groq-secret")
    monkeypatch.setattr(settings, "cloudflare_api_token", "cf-secret")
    monkeypatch.setattr(settings, "cloudflare_account_id", "f" * 32)
    monkeypatch.setattr(settings, "cloudflare_fallback_enabled", False)
    monkeypatch.setattr(providers, "_failures", {})
    post = Mock()
    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(llm, "_gemini_client", Mock(side_effect=AssertionError("Gemini disabled")))
    return post


def response(content='{"summary":"Python developer"}'):
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}],
                                    "usage": {"total_tokens": 123}})


def generate():
    return llm.generate_structured_output(system_prompt="system", user_prompt="private-resume",
                                          response_schema=CandidateProfileSchema)


def test_primary_and_redacted_usage(chat, caplog):
    chat.return_value = response()
    with caplog.at_level(logging.INFO):
        assert generate().summary == "Python developer"
    body = chat.call_args.kwargs["json"]
    assert body["model"] == settings.groq_profile_model
    assert "reasoning_format" not in body and body["include_reasoning"] is False
    assert next(providers.routes(JobProfileSchema)).model == settings.groq_profile_model
    assert next(providers.routes(InterviewBlueprintSchema)).model == settings.groq_model
    assert llm.last_model() == "groq:" + settings.groq_profile_model
    assert "total_tokens=123" in caplog.text
    for value in ("groq-secret", "private-resume", "Python developer"):
        assert value not in caplog.text


@pytest.mark.parametrize("failure", [
    httpx.Response(429), httpx.Response(503), httpx.Response(504), httpx.ReadTimeout("slow"),
    response("broken"), response('{"skills":5}'), response("{}"), httpx.Response(200, json={}),
])
def test_explicit_fallback(chat, monkeypatch, failure):
    monkeypatch.setattr(settings, "cloudflare_fallback_enabled", True)
    chat.side_effect = [failure, response()]
    assert generate().summary == "Python developer"
    first, second = chat.call_args_list
    assert first.args[0].startswith("https://api.groq.com/")
    assert second.args[0].startswith("https://api.cloudflare.com/")
    assert second.kwargs["headers"]["Authorization"] == "Bearer cf-secret"
    assert "reasoning_effort" not in second.kwargs["json"]
    assert llm.last_model() == "cloudflare:" + settings.cloudflare_model


def test_no_implicit_fallback_or_gemini(chat, monkeypatch):
    chat.return_value = httpx.Response(503)
    with pytest.raises(llm.AIServiceUnavailable):
        generate()
    chat.assert_called_once()
    monkeypatch.setattr(settings, "groq_api_key", "")
    with pytest.raises(llm.AIServiceUnavailable):
        generate()
    chat.assert_called_once()


def test_outage_cooldown_and_recovery(chat, monkeypatch):
    clock = Mock(return_value=100)
    monkeypatch.setattr(providers.time, "monotonic", clock)
    monkeypatch.setattr(settings, "cloudflare_fallback_enabled", True)
    chat.return_value = httpx.Response(503)
    for _ in range(3):
        with pytest.raises(llm.AIServiceUnavailable):
            generate()
    assert chat.call_count == 4
    clock.return_value = 146
    chat.return_value = response()
    assert generate().summary == "Python developer"
    assert chat.call_count == 5
