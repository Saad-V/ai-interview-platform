from functools import lru_cache
from pathlib import Path

from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


class Settings(BaseSettings):
    database_url: str
    llm_provider: Literal["sarvam"] = "sarvam"
    sarvam_api_key: str | None = None
    sarvam_base_url: str = "https://api.sarvam.ai/v2"
    sarvam_model: str = "sarvam-105b-conversations"
    sarvam_preparation_model: str | None = None
    sarvam_live_model: str | None = None
    sarvam_evaluation_model: str | None = None
    sarvam_report_model: str | None = None
    sarvam_timeout_seconds: float = Field(default=20.0, gt=0, le=120)
    sarvam_live_stream: bool = True
    sarvam_speech_enabled: bool = True
    sarvam_speech_pricing_plan: Literal["payg", "pro", "growth", "business"] = "payg"
    sarvam_tts_model: Literal["bulbul:v4-flash", "bulbul:v3"] = "bulbul:v4-flash"
    sarvam_tts_speaker: str | None = None
    sarvam_speech_segment_seconds: int = Field(default=90, ge=15, le=180)
    interview_preparation_lease_seconds: int = Field(default=600, ge=300, le=1800)
    sarvam_max_output_tokens: int = Field(default=2048, gt=0, le=16384)
    # Blueprints contain several questions and a rubric for each one. Keep a
    # separate, larger budget so shorter profile/evaluation calls stay cheap.
    # 4096 is compatible with Sarvam's documented Starter-plan chat ceiling.
    sarvam_blueprint_max_output_tokens: int = Field(default=4096, gt=0, le=16384)
    # A rubric evaluation returns four criterion rows plus compact feedback.
    # Keep its budget independent from the live controller and general tasks.
    sarvam_evaluation_max_output_tokens: int = Field(default=4096, gt=0, le=4096)
    libreoffice_path: str | None = None
    document_storage_root: Path = Path("storage")
    integration_encryption_key: str | None = None
    public_app_url: str | None = None
    google_client_id: str | None = None
    google_client_secret: str | None = None
    google_redirect_uri: str | None = None
    email_backend: Literal["resend", "mailpit"] = "resend"
    mailpit_smtp_port: int = Field(default=1025, ge=1, le=65535)
    resend_api_key: str | None = None
    resend_from_email: str | None = None
    resend_webhook_secret: str | None = None

    email_invitation_subject: str = "Interview invitation"
    email_reminder_subject: str = "Interview reminder"
    billing_statement_email_enabled: bool = False
    operations_metrics_token: str | None = None
    operational_metadata_retention_days: int = Field(default=90, ge=30, le=3650)
    razorpay_key_id: str | None = None
    razorpay_key_secret: str | None = None
    razorpay_webhook_secret: str | None = None
    document_conversion_timeout_seconds: float = Field(default=20.0, gt=0, le=120)
    jwt_secret_key: str | None = None
    access_token_expire_minutes: int = Field(default=15, gt=0)
    refresh_token_expire_days: int = Field(default=30, gt=0)
    refresh_cookie_secure: bool = False
    refresh_cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    refresh_cookie_domain: str | None = None
    cors_allowed_origins: str = "http://localhost:5173"
    deepgram_stt_key: str | None = None
    evaluation_worker_poll_seconds: float = Field(default=1.0, gt=0, le=30)
    evaluation_job_lease_seconds: int = Field(default=300, gt=0, le=3600)
    evaluation_job_max_attempts: int = Field(default=3, ge=1, le=10)

    @property
    def email_from_address(self) -> str | None:
        return "interviews@aiin.test" if self.email_backend == "mailpit" else self.resend_from_email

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
