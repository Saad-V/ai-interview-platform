"""Interfaces shared by language-model providers."""

from typing import Protocol, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


class StructuredOutputProvider(Protocol):
    """Port used by application services to request validated model output."""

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
        """Generate JSON and validate it against ``response_schema``."""
        ...
