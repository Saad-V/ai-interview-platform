"""Application-facing LLM gateway.

Services depend on this stable function rather than a vendor SDK. The concrete
provider can be replaced through configuration without changing business code.
"""

from threading import Lock
from typing import Literal, TypeVar

from pydantic import BaseModel

from app.ai.providers import SarvamProvider
from app.ai.providers.errors import LLMConfigurationError
from app.ai.providers.base import StructuredOutputProvider
from app.core.config import settings

T = TypeVar("T", bound=BaseModel)
ModelTask = Literal["default", "preparation", "live", "evaluation", "report"]


class _ProviderRegistry:
    """Small composition root for the active LLM provider."""

    def __init__(self) -> None:
        self._provider: StructuredOutputProvider | None = None
        self._lock = Lock()

    def get(self) -> StructuredOutputProvider:
        # Preparation now makes two concurrent model calls. Protect lazy
        # initialization so those calls cannot create duplicate HTTP clients.
        with self._lock:
            if self._provider is None:
                if settings.llm_provider != "sarvam":
                    raise LLMConfigurationError(
                        f"Unsupported LLM_PROVIDER: {settings.llm_provider!r}."
                    )
                self._provider = SarvamProvider(
                    api_key=settings.sarvam_api_key,
                    base_url=settings.sarvam_base_url,
                    timeout_seconds=settings.sarvam_timeout_seconds,
                    max_output_tokens=settings.sarvam_max_output_tokens,
                )
            return self._provider

    def close(self) -> None:
        with self._lock:
            provider = self._provider
            self._provider = None
        if provider is not None and hasattr(provider, "close"):
            provider.close()  # type: ignore[attr-defined]


_registry = _ProviderRegistry()


def _model_for_task(task: ModelTask) -> str:
    if task == "default":
        return settings.sarvam_model
    override = getattr(settings, f"sarvam_{task}_model", None)
    return override or settings.sarvam_model


def generate_structured_output(
    *,
    system_prompt: str,
    user_prompt: str,
    response_schema: type[T],
    temperature: float = 0.2,
    task: ModelTask = "default",
    max_output_tokens: int | None = None,
) -> T:
    """Generate and validate a Pydantic response through the configured provider."""
    provider = _registry.get()
    model = _model_for_task(task)
    return provider.generate_structured_output(
        model=model,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        response_schema=response_schema,
        temperature=temperature,
        max_output_tokens=max_output_tokens,
    )



def validate_provider_configuration() -> None:
    """Fail during application startup when the configured provider is unusable."""
    if settings.llm_provider != "sarvam":
        raise LLMConfigurationError(
            f"Unsupported LLM_PROVIDER: {settings.llm_provider!r}."
        )
    if not settings.sarvam_api_key or not settings.sarvam_api_key.strip():
        raise LLMConfigurationError(
            "SARVAM_API_KEY is required. Add it to the backend .env file."
        )
    if not settings.sarvam_base_url.startswith("https://"):
        raise LLMConfigurationError(
            "SARVAM_BASE_URL must use HTTPS outside local tests."
        )
    if not settings.sarvam_base_url.rstrip("/").endswith(("/v1", "/v2")):
        raise LLMConfigurationError(
            "SARVAM_BASE_URL must end in the supported API version (/v1 or /v2)."
        )

    configured_models = [
        settings.sarvam_model,
        settings.sarvam_preparation_model,
        settings.sarvam_live_model,
        settings.sarvam_evaluation_model,
        settings.sarvam_report_model,
    ]
    if any(model and not model.strip() for model in configured_models):
        raise LLMConfigurationError("Configured Sarvam model IDs must not be blank.")

    base_version = settings.sarvam_base_url.rstrip("/").rsplit("/", 1)[-1]
    all_models = {model for model in configured_models if model}
    v1_only_models = {"sarvam-105b-conversations"}
    v2_only_models = {
        "glm5.3", "glm5.3-flash", "gemma4",
        "deepseekv4.1-flash-1017", "deepseekv4-pro", "kimi-k3.1-pro",
    }
    if base_version == "v2" and all_models & v1_only_models:
        raise LLMConfigurationError(
            "sarvam-105b-conversations requires SARVAM_BASE_URL=https://api.sarvam.ai/v1."
        )
    if base_version == "v1" and all_models & v2_only_models:
        raise LLMConfigurationError(
            "The configured Token Factory model requires SARVAM_BASE_URL=https://api.sarvam.ai/v2."
        )


def close_provider() -> None:
    """Close provider resources during application shutdown."""
    _registry.close()
