import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_cookie_samesite_none_requires_secure_transport():
    with pytest.raises(ValidationError, match="REFRESH_COOKIE_SECURE"):
        Settings(
            database_url="sqlite+pysqlite:///:memory:",
            refresh_cookie_samesite="none",
            refresh_cookie_secure=False,
        )


def test_cors_origins_are_parsed_from_comma_separated_configuration():
    settings = Settings(
        database_url="sqlite+pysqlite:///:memory:",
        cors_allowed_origins="https://app.example.com, http://localhost:5173",
    )

    assert settings.parsed_cors_allowed_origins == [
        "https://app.example.com",
        "http://localhost:5173",
    ]


def test_empty_cors_origin_list_fails_early():
    with pytest.raises(ValidationError, match="CORS_ALLOWED_ORIGINS"):
        Settings(
            database_url="sqlite+pysqlite:///:memory:",
            cors_allowed_origins=" , ",
        )


def test_evaluation_output_budget_defaults_to_4096_tokens():
    settings = Settings(database_url="sqlite+pysqlite:///:memory:")
    assert settings.sarvam_evaluation_max_output_tokens == 4096


def test_evaluation_output_budget_rejects_values_above_starter_limit():
    with pytest.raises(ValidationError, match="sarvam_evaluation_max_output_tokens"):
        Settings(
            database_url="sqlite+pysqlite:///:memory:",
            sarvam_evaluation_max_output_tokens=4097,
        )
