"""Sarvam Token Factory chat-completions adapter.

The adapter intentionally performs no hidden retries. Retry policy belongs to
an orchestration layer that knows whether a request is on the live-interview
critical path or in an offline worker.
"""

from __future__ import annotations

from typing import TypeVar

import httpx
from app.services.usage_meter import record_provider_usage
from pydantic import BaseModel, ValidationError

from app.ai.providers.errors import (
    LLMAuthenticationError,
    LLMConfigurationError,
    LLMConnectionError,
    LLMInvalidResponseError,
    LLMOutputTruncatedError,
    LLMQuotaExceededError,
    LLMRateLimitError,
    LLMRequestError,
    LLMTimeoutError,
    LLMUnavailableError,
)

T = TypeVar("T", bound=BaseModel)


class SarvamProvider:
    """Synchronous Sarvam chat client using the documented HTTP API."""

    def __init__(
        self,
        *,
        api_key: str | None,
        base_url: str,
        timeout_seconds: float = 20.0,
        max_output_tokens: int = 2048,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._api_key = api_key.strip() if api_key else None
        self._base_url = base_url.rstrip("/")
        self._timeout_seconds = timeout_seconds
        self._max_output_tokens = max_output_tokens
        self._client = httpx.Client(
            timeout=httpx.Timeout(timeout_seconds, connect=min(5.0, timeout_seconds)),
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def generate_structured_output(
        self,
        *,
        model: str,
        system_prompt: str,
        user_prompt: str,
        response_schema: type[T],
        temperature: float,
        max_output_tokens: int | None = None,
    ) -> T:
        if not self._api_key:
            raise LLMConfigurationError(
                "SARVAM_API_KEY is not configured. Set it before making AI requests."
            )
        if not model.strip():
            raise LLMConfigurationError("A Sarvam model ID must be configured.")
        if not system_prompt.strip() or not user_prompt.strip():
            raise ValueError("System prompt and user prompt must not be empty.")

        output_token_budget = (
            self._max_output_tokens
            if max_output_tokens is None
            else max_output_tokens
        )
        if type(output_token_budget) is not int or not 1 <= output_token_budget <= 16384:
            raise LLMConfigurationError(
                "max_output_tokens must be an integer between 1 and 16384 "
                "for the configured Token Factory plan."
            )

        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": temperature,
            "max_tokens": output_token_budget,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": response_schema.__name__,
                    "strict": False,
                    "schema": response_schema.model_json_schema(),
                },
            },
        }

        try:
            response = self._client.post(
                f"{self._base_url}/chat/completions",
                headers={
                    "api-subscription-key": self._api_key,
                    "Content-Type": "application/json",
                },
                json=payload,
            )
        except httpx.TimeoutException as exc:
            record_provider_usage(model, {}, "timeout")
            raise LLMTimeoutError(
                f"Sarvam request timed out after {self._timeout_seconds:g}s."
            ) from exc
        except httpx.ConnectError as exc:
            record_provider_usage(model, {}, "connection_error")
            raise LLMConnectionError("Could not connect to Sarvam Token Factory.") from exc
        except httpx.HTTPError as exc:
            record_provider_usage(model, {}, "transport_error")
            raise LLMConnectionError("Sarvam HTTP transport failed.") from exc

        if response.is_error:
            record_provider_usage(model, {}, f"http_{response.status_code}")
            self._raise_for_status(response)

        try:
            response_data = response.json()
            if isinstance(response_data, dict):
                record_provider_usage(model, response_data, "response")
            choice = response_data["choices"][0]
            finish_reason = choice.get("finish_reason")
            if finish_reason == "length":
                usage = response_data.get("usage") or {}
                completion_tokens = usage.get("completion_tokens")
                token_detail = (
                    f" Provider reported {completion_tokens} completion tokens."
                    if isinstance(completion_tokens, int)
                    else ""
                )
                raise LLMOutputTruncatedError(
                    "Sarvam stopped generation because max_tokens was reached "
                    f"({output_token_budget}).{token_detail}"
                )
            content = choice["message"]["content"]
        except LLMOutputTruncatedError:
            raise
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMInvalidResponseError(
                "Sarvam returned an unexpected chat-completion response shape."
            ) from exc

        if not isinstance(content, str) or not content.strip():
            raise LLMInvalidResponseError("Sarvam returned an empty assistant response.")

        try:
            return response_schema.model_validate_json(content)
        except ValidationError as exc:
            raise LLMInvalidResponseError(
                f"Sarvam response did not match {response_schema.__name__}."
            ) from exc

    @staticmethod
    def _raise_for_status(response: httpx.Response) -> None:
        status_code = response.status_code
        safe_detail = f"Sarvam request failed with HTTP {status_code}."

        if status_code in (401, 403):
            raise LLMAuthenticationError(
                "Sarvam rejected the API key. Verify SARVAM_API_KEY."
            )
        if status_code == 402:
            raise LLMQuotaExceededError(
                "Sarvam account quota is exhausted. Check available credits."
            )
        if status_code == 429:
            raise LLMRateLimitError(
                "Sarvam rate limit reached. Retry according to the request's execution policy."
            )
        if status_code in (500, 502, 503, 504):
            raise LLMUnavailableError(
                "Sarvam is temporarily unavailable or overloaded."
            )
        if status_code in (400, 404, 413, 422):
            raise LLMRequestError(
                f"{safe_detail} Check the model ID, endpoint version, and request parameters."
            )
        raise LLMRequestError(safe_detail)
