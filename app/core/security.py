import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from pwdlib import PasswordHash

from app.core.config import settings

password_hash = PasswordHash.recommended()
JWT_ALGORITHM = "HS256"


def _get_jwt_secret() -> str:
    secret = settings.jwt_secret_key
    if secret is None or len(secret) < 32:
        raise RuntimeError(
            "JWT_SECRET_KEY must be configured with at least 32 characters."
        )
    return secret


def validate_jwt_configuration() -> None:
    _get_jwt_secret()


def hash_password(password: str) -> str:
    return password_hash.hash(password)


def verify_password(password: str, hashed_password: str) -> bool:
    return password_hash.verify(password, hashed_password)


def create_access_token(subject: str) -> str:
    expires_at = datetime.now(timezone.utc) + timedelta(
        minutes=settings.access_token_expire_minutes
    )
    return jwt.encode(
        {"sub": subject, "type": "access", "exp": expires_at},
        _get_jwt_secret(),
        algorithm=JWT_ALGORITHM,
    )


def decode_access_token(token: str) -> dict[str, Any]:
    payload = jwt.decode(
        token,
        _get_jwt_secret(),
        algorithms=[JWT_ALGORITHM],
        options={"require": ["exp", "sub", "type"]},
    )
    if payload.get("type") != "access":
        raise jwt.InvalidTokenError("Token is not an access token.")
    return payload


def create_speech_ticket(user_id: str, session_id: str, version: int) -> str:
    return jwt.encode(
        {"sub": user_id, "type": "speech", "session": session_id, "version": version,
         "exp": datetime.now(timezone.utc) + timedelta(seconds=45)},
        _get_jwt_secret(), algorithm=JWT_ALGORITHM,
    )


def decode_speech_ticket(token: str, session_id: str) -> dict[str, Any]:
    payload = jwt.decode(token, _get_jwt_secret(), algorithms=[JWT_ALGORITHM],
                         options={"require": ["exp", "sub", "type", "session", "version"]})
    if payload["type"] != "speech" or payload["session"] != session_id or type(payload["version"]) is not int:
        raise jwt.InvalidTokenError("Invalid speech ticket.")
    return payload


def create_refresh_token() -> str:
    """Create a cryptographically random opaque refresh token."""
    return secrets.token_urlsafe(48)


def hash_refresh_token(token: str) -> str:
    """Persist only a SHA-256 digest; never store the bearer secret itself."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
