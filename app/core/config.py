from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import Literal


class Settings(BaseSettings):
    database_url: str
    ai_provider: Literal["groq", "gemini"] = "groq"
    groq_api_key: str = ""
    groq_profile_model: str = "openai/gpt-oss-20b"
    groq_model: str = "openai/gpt-oss-120b"
    cloudflare_fallback_enabled: bool = False
    cloudflare_account_id: str = ""
    cloudflare_api_token: str = ""
    cloudflare_model: str = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"
    gemini_api_key: str = ""
    gemini_api_key_2: str = ""
    jwt_secret_key: str | None = None
    access_token_expire_minutes: int = Field(default=30, gt=0)
    deepgram_stt_key: str | None = None
    gemini_model: str = "gemini-3.6-flash"
    gemini_fallback_models: list[str] = Field(default_factory=lambda: ["gemini-3.5-flash", "gemini-3.1-flash-lite"])

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
