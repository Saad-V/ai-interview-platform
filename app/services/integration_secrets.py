import hashlib
import secrets

from cryptography.fernet import Fernet
from fastapi import HTTPException

from app.core.config import settings


def opaque_token() -> str:
    return secrets.token_urlsafe(32)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def cipher() -> Fernet:
    try:
        return Fernet(settings.integration_encryption_key or "")
    except ValueError as exc:
        raise HTTPException(503, "Integration encryption is not configured.") from exc


def encrypt(value: str) -> str:
    return cipher().encrypt(value.encode()).decode()


def decrypt(value: str) -> str:
    return cipher().decrypt(value.encode()).decode()
