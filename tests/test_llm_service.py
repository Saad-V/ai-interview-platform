import json

import httpx
import pytest
from pydantic import BaseModel, Field

from app.ai.providers.errors import (
    LLMAuthenticationError,
    LLMConfigurationError,
    LLMInvalidResponseError,
    LLMOutputTruncatedError,
    LLMRateLimitError,
    LLMUnavailableError,
)
from app.ai.providers.sarvam import SarvamProvider
from app.ai import llm


class ExampleOutput(BaseModel):
    answer: str = Field(min_length=1)
    confidence: int = Field(ge=0, le=100)


def _provider(handler, *, api_key="test-key"):
    return SarvamProvider(
        api_key=api_key,
        base_url="https://api.sarvam.ai/v1",
        timeout_seconds=2,
        max_output_tokens=128,
        transport=httpx.MockTransport(handler),
    )


def test_sarvam_provider_sends_structured_request_and_validates_response():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["headers"] = request.headers
        seen["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": '{"answer":"Use an interrupt","confidence":95}',
                        }
                    }
                ]
            },
        )

    provider = _provider(handler)
    try:
        result = provider.generate_structured_output(
            model="sarvam-105b-conversations",
            system_prompt="Return a structured answer.",
            user_prompt="What is an interrupt?",
            response_schema=ExampleOutput,
            temperature=0.0,
        )
    finally:
        provider.close()

    assert result.answer == "Use an interrupt"
    assert result.confidence == 95
    assert seen["url"] == "https://api.sarvam.ai/v1/chat/completions"
    assert seen["headers"]["api-subscription-key"] == "test-key"
    assert seen["payload"]["model"] == "sarvam-105b-conversations"
    assert seen["payload"]["response_format"]["type"] == "json_schema"
    assert seen["payload"]["max_tokens"] == 128


def test_sarvam_provider_fails_before_network_when_api_key_missing():
    request_count = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        return httpx.Response(200, json={})

    provider = _provider(handler, api_key=None)
    try:
        with pytest.raises(LLMConfigurationError, match="SARVAM_API_KEY"):
            provider.generate_structured_output(
                model="sarvam-105b-conversations",
                system_prompt="system",
                user_prompt="user",
                response_schema=ExampleOutput,
                temperature=0.0,
            )
    finally:
        provider.close()

    assert request_count == 0


@pytest.mark.parametrize(
    ("status_code", "expected_error"),
    [
        (403, LLMAuthenticationError),
        (429, LLMRateLimitError),
        (503, LLMUnavailableError),
    ],
)
def test_sarvam_provider_maps_http_failures_without_hidden_retries(
    status_code, expected_error
):
    request_count = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        return httpx.Response(status_code, json={"detail": "provider error"})

    provider = _provider(handler)
    try:
        with pytest.raises(expected_error):
            provider.generate_structured_output(
                model="sarvam-105b-conversations",
                system_prompt="system",
                user_prompt="user",
                response_schema=ExampleOutput,
                temperature=0.0,
            )
    finally:
        provider.close()

    assert request_count == 1


def test_sarvam_provider_rejects_schema_invalid_json():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"answer":"missing confidence"}'}}]},
        )

    provider = _provider(handler)
    try:
        with pytest.raises(LLMInvalidResponseError, match="did not match ExampleOutput"):
            provider.generate_structured_output(
                model="sarvam-105b-conversations",
                system_prompt="system",
                user_prompt="user",
                response_schema=ExampleOutput,
                temperature=0.0,
            )
    finally:
        provider.close()


def test_llm_gateway_uses_task_specific_model(monkeypatch):
    class FakeProvider:
        def generate_structured_output(self, **kwargs):
            return kwargs

    monkeypatch.setattr(llm._registry, "_provider", FakeProvider())
    monkeypatch.setattr(llm.settings, "sarvam_live_model", "live-test-model")

    result = llm.generate_structured_output(
        system_prompt="system",
        user_prompt="user",
        response_schema=ExampleOutput,
        task="live",
    )

    assert result["model"] == "live-test-model"


def test_provider_configuration_fails_fast_without_api_key(monkeypatch):
    monkeypatch.setattr(llm.settings, "sarvam_api_key", None)

    with pytest.raises(LLMConfigurationError, match="SARVAM_API_KEY is required"):
        llm.validate_provider_configuration()


def test_provider_configuration_rejects_conversation_model_on_v2(monkeypatch):
    monkeypatch.setattr(llm.settings, "sarvam_api_key", "test-key")
    monkeypatch.setattr(llm.settings, "sarvam_base_url", "https://api.sarvam.ai/v2")
    monkeypatch.setattr(llm.settings, "sarvam_model", "sarvam-105b-conversations")
    monkeypatch.setattr(llm.settings, "sarvam_preparation_model", None)
    monkeypatch.setattr(llm.settings, "sarvam_live_model", None)
    monkeypatch.setattr(llm.settings, "sarvam_evaluation_model", None)
    monkeypatch.setattr(llm.settings, "sarvam_report_model", None)

    with pytest.raises(LLMConfigurationError, match="requires SARVAM_BASE_URL.*v1"):
        llm.validate_provider_configuration()


def test_provider_registry_initializes_one_client_under_concurrency(monkeypatch):
    import concurrent.futures

    instances = []

    class FakeSarvamProvider:
        def __init__(self, **_kwargs):
            instances.append(self)

    monkeypatch.setattr(llm, "SarvamProvider", FakeSarvamProvider)
    monkeypatch.setattr(llm.settings, "sarvam_api_key", "test-key")
    registry = llm._ProviderRegistry()

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
        providers = list(executor.map(lambda _index: registry.get(), range(8)))

    assert len(instances) == 1
    assert all(provider is instances[0] for provider in providers)
    registry.close()


def test_sarvam_provider_reports_output_truncation_before_json_parsing():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "length",
                        "message": {"content": '{"answer":"unfinished'},
                    }
                ],
                "usage": {"completion_tokens": 128},
            },
        )

    provider = _provider(handler)
    try:
        with pytest.raises(LLMOutputTruncatedError, match=r"max_tokens was reached \(128\)"):
            provider.generate_structured_output(
                model="sarvam-105b-conversations",
                system_prompt="system",
                user_prompt="user",
                response_schema=ExampleOutput,
                temperature=0.0,
            )
    finally:
        provider.close()


def test_sarvam_provider_accepts_per_request_output_budget():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": '{"answer":"ok","confidence":90}'
                        },
                    }
                ]
            },
        )

    provider = _provider(handler)
    try:
        provider.generate_structured_output(
            model="sarvam-105b-conversations",
            system_prompt="system",
            user_prompt="user",
            response_schema=ExampleOutput,
            temperature=0.0,
            max_output_tokens=4096,
        )
    finally:
        provider.close()

    assert seen["payload"]["max_tokens"] == 4096


def test_llm_gateway_forwards_explicit_output_budget(monkeypatch):
    class FakeProvider:
        def generate_structured_output(self, **kwargs):
            return kwargs

    monkeypatch.setattr(llm._registry, "_provider", FakeProvider())

    result = llm.generate_structured_output(
        system_prompt="system",
        user_prompt="user",
        response_schema=ExampleOutput,
        max_output_tokens=4096,
    )

    assert result["max_output_tokens"] == 4096
