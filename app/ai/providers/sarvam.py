"""Sarvam Token Factory chat-completions adapter.

The adapter intentionally performs no hidden retries. Retry policy belongs to
an orchestration layer that knows whether a request is on the live-interview
critical path or in an offline worker.
"""

from __future__ import annotations

import json
from time import monotonic
from typing import TypeVar

import httpx
from app.services.interview_events import record_interview_event
from app.services.usage_meter import record_provider_usage, scope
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
        stream: bool = False,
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

        headers = {"api-subscription-key": self._api_key, "Content-Type": "application/json"}
        try:
            if stream:
                response_data = self._read_stream(model, payload, headers)
            else:
                response = self._client.post(f"{self._base_url}/chat/completions", headers=headers, json=payload)
                if response.is_error:
                    record_provider_usage(model, {}, f"http_{response.status_code}")
                    self._raise_for_status(response)
                try:
                    response_data = response.json()
                except ValueError as exc:
                    record_provider_usage(model, {}, "invalid_json")
                    raise LLMInvalidResponseError("Sarvam returned invalid JSON.") from exc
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

        try:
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

    def _read_stream(self, model: str, payload: dict, headers: dict) -> dict:
        started = monotonic()
        first_token_ms = None
        chunks: list[str] = []
        response_usage: dict = {}
        size = 0
        request_id = None
        finish_reason = None
        complete = False
        try:
            with self._client.stream(
                "POST", f"{self._base_url}/chat/completions", headers={**headers, "Accept": "text/event-stream"},
                json={**payload, "stream": True, "stream_options": {"include_usage": True}},
            ) as response:
                if response.is_error:
                    record_provider_usage(model, {}, f"http_{response.status_code}")
                    self._raise_for_status(response)
                for line in response.iter_lines():
                    if monotonic() - started > self._timeout_seconds:
                        raise httpx.ReadTimeout("Sarvam stream exceeded its time budget.")
                    if not line.startswith("data:"):
                        continue
                    event = line[5:].strip()
                    if event == "[DONE]":
                        complete = True
                        break
                    chunk = json.loads(event)
                    if chunk.get("error"):
                        raise ValueError("Sarvam sent an in-stream error.")
                    request_id = chunk.get("id") or request_id
                    if isinstance(chunk.get("usage"), dict):
                        response_usage = chunk["usage"]
                    for choice in chunk.get("choices", []):
                        finish_reason = choice.get("finish_reason") or finish_reason
                        token = (choice.get("delta") or {}).get("content")
                        if isinstance(token, str) and token:
                            if first_token_ms is None:
                                first_token_ms = round((monotonic() - started) * 1000)
                            size += len(token)
                            if size > 32_768:
                                raise ValueError("Live decision exceeded its response limit.")
                            chunks.append(token)
            if not complete:
                raise ValueError("Sarvam stream ended before completion.")
        except (ValueError, TypeError, AttributeError) as exc:
            record_provider_usage(model, {"id": request_id, "usage": response_usage}, "invalid_stream")
            raise LLMInvalidResponseError("Sarvam returned an incomplete or invalid decision stream.") from exc
        finally:
            usage_scope = scope.get()
            if usage_scope and usage_scope.session_id:
                record_interview_event(
                    usage_scope.session_id, usage_scope.runtime_version, "llm.stream",
                    first_token_ms=first_token_ms, total_ms=round((monotonic() - started) * 1000), completed=complete,
                )
        # Decisions remain structured. The interviewer reads their validated text.
        return {"id": request_id, "usage": response_usage, "choices": [
            {"finish_reason": finish_reason, "message": {"content": "".join(chunks)}},
        ]}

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
