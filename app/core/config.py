from functools import lru_cache

from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


class Settings(BaseSettings):
    database_url: str
    llm_provider: Literal["sarvam"] = "sarvam"
    sarvam_api_key: str | None = None
    sarvam_base_url: str = "https://api.sarvam.ai/v1"
    sarvam_model: str = "sarvam-105b-conversations"
    sarvam_preparation_model: str | None = None
    sarvam_live_model: str | None = None
    sarvam_evaluation_model: str | None = None
    sarvam_report_model: str | None = None
    sarvam_timeout_seconds: float = Field(default=20.0, gt=0, le=120)
    sarvam_max_output_tokens: int = Field(default=2048, gt=0, le=16384)
    # Blueprints contain several questions and a rubric for each one. Keep a
    # separate, larger budget so shorter profile/evaluation calls stay cheap.
    # 4096 is compatible with Sarvam's documented Starter-plan chat ceiling.
    sarvam_blueprint_max_output_tokens: int = Field(default=4096, gt=0, le=16384)
    libreoffice_path: str | None = None
    document_conversion_timeout_seconds: float = Field(default=20.0, gt=0, le=120)
    jwt_secret_key: str | None = None
    access_token_expire_minutes: int = Field(default=15, gt=0)
    refresh_token_expire_days: int = Field(default=30, gt=0)
    refresh_cookie_secure: bool = False
    refresh_cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    refresh_cookie_domain: str | None = None
    cors_allowed_origins: str = "http://localhost:5173"
    deepgram_stt_key: str | None = None

    @property
    def parsed_cors_allowed_origins(self) -> list[str]:
        return [
            origin.strip()
            for origin in self.cors_allowed_origins.split(",")
            if origin.strip()
        ]

    @model_validator(mode="after")
    def validate_auth_cookie_settings(self):
        if self.refresh_cookie_samesite == "none" and not self.refresh_cookie_secure:
            raise ValueError(
                "REFRESH_COOKIE_SECURE must be true when REFRESH_COOKIE_SAMESITE=none."
            )
        if not self.parsed_cors_allowed_origins:
            raise ValueError("CORS_ALLOWED_ORIGINS must contain at least one origin.")
        return self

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