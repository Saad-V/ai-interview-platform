import json
import logging
import time
from typing import Type, TypeVar

import httpx
from google import genai
from google.genai import errors, types
from pydantic import BaseModel

from app.core.config import settings

MAX_RETRIES = 3
INITIAL_DELAY = 5
logger = logging.getLogger(__name__)


class AIServiceUnavailable(RuntimeError):
    """The configured Gemini models could not serve the request temporarily."""


T = TypeVar("T", bound=BaseModel)

primary_client = genai.Client(api_key=settings.gemini_api_key)
secondary_client = genai.Client(api_key=settings.gemini_api_key_2) if settings.gemini_api_key_2 else primary_client


def _build_model_sequence() -> list[str]:
    models = [settings.gemini_model]
    for fallback in settings.gemini_fallback_models:
        if fallback and fallback not in models:
            models.append(fallback)
    return models


def _client_for_attempt(attempt: int) -> genai.Client:
    if attempt == 0 or not settings.gemini_api_key_2:
        return primary_client
    return secondary_client


def _try_generate(
    *,
    client: genai.Client,
    model: str,
    system_prompt: str,
    user_prompt: str,
    response_schema: Type[T],
    temperature: float,
) -> T:
    response = client.models.generate_content(
        model=model,
        contents=user_prompt,
        config=types.GenerateContentConfig(
            system_instruction=system_prompt,
            response_mime_type="application/json",
            response_schema=response_schema,
            temperature=temperature,
        ),
    )

    if response.parsed is not None:
        return response.parsed

    raw_text = getattr(response, "text", None)
    if raw_text:
        try:
            return response_schema.model_validate_json(raw_text)
        except Exception:
            try:
                return response_schema.model_validate(json.loads(raw_text))
            except Exception:
                pass

    raise ValueError("Gemini response did not contain a valid parsed model or JSON payload.")


def generate_structured_output(
    *,
    system_prompt: str,
    user_prompt: str,
    response_schema: Type[T],
    temperature: float = 0.2,
) -> T:
    last_transient_error: Exception | None = None
    last_missing_model: errors.ClientError | None = None

    for model in _build_model_sequence():
        for attempt in range(MAX_RETRIES):
            try:
                return _try_generate(
                    client=_client_for_attempt(attempt),
                    model=model,
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    response_schema=response_schema,
                    temperature=temperature,
                )
            except (errors.APIError, httpx.TransportError) as exc:
                if isinstance(exc, errors.ClientError) and exc.code == 404:
                    last_missing_model = exc
                    break
                if isinstance(exc, errors.APIError) and not (
                    exc.code in (408, 429) or 500 <= exc.code < 600
                ):
                    raise
                last_transient_error = exc

            if attempt < MAX_RETRIES - 1:
                delay = INITIAL_DELAY * (2 ** attempt)
                logger.warning("Gemini model %s temporarily unavailable. Retrying in %ss.", model, delay)
                time.sleep(delay)

    if last_transient_error is not None:
        raise AIServiceUnavailable("All available Gemini models failed temporarily.") from last_transient_error
    if last_missing_model is not None:
        raise last_missing_model

    raise RuntimeError("No Gemini model is configured.")
