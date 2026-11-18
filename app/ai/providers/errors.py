"""Provider-agnostic errors raised by the AI integration layer."""


class LLMProviderError(RuntimeError):
    """Base class for failures returned by an LLM provider."""

    http_status = 502
    public_message = "The AI provider could not complete the request."


class LLMConfigurationError(LLMProviderError):
    """The provider is not configured correctly."""

    http_status = 500
    public_message = "The AI provider is not configured correctly."


class LLMAuthenticationError(LLMProviderError):
    """The provider rejected the configured credentials."""

    http_status = 502
    public_message = "The AI provider rejected its configured credentials."


class LLMQuotaExceededError(LLMProviderError):
    """The provider account has no available credits/quota."""

    http_status = 503
    public_message = "The AI provider quota is temporarily unavailable."


class LLMRateLimitError(LLMProviderError):
    """The provider rate-limited the request."""

    http_status = 503
    public_message = "The AI provider is rate-limiting requests. Please retry."


class LLMUnavailableError(LLMProviderError):
    """The provider is temporarily unavailable or overloaded."""

    http_status = 503
    public_message = "The AI provider is temporarily unavailable."


class LLMTimeoutError(LLMProviderError):
    """The provider did not respond within the configured timeout."""

    http_status = 504
    public_message = "The AI provider timed out. Please retry."


class LLMConnectionError(LLMProviderError):
    """The application could not connect to the provider."""

    http_status = 503
    public_message = "The AI provider could not be reached."


class LLMRequestError(LLMProviderError):
    """The provider rejected the request, usually due to invalid parameters."""

    http_status = 502
    public_message = "The AI provider rejected the request."


class LLMInvalidResponseError(LLMProviderError):
    """The provider returned an empty or schema-invalid response."""

    http_status = 502
    public_message = "The AI provider returned an invalid response."


class LLMOutputTruncatedError(LLMInvalidResponseError):
    """The provider stopped generation at its configured output-token limit."""

    public_message = (
        "The AI model response was cut off. Increase its output-token budget "
        "or reduce the requested response size."
    )
