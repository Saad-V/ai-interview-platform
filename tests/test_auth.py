import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.core import security
from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)
from app.models.refresh_token import RefreshToken
from app.services import auth_service
from app.schemas.auth import UserCreate


def test_password_hash_verifies_only_the_original_password():
    hashed_password = hash_password("correct-horse-battery-staple")

    assert verify_password("correct-horse-battery-staple", hashed_password)
    assert not verify_password("not-the-password", hashed_password)


def test_access_token_round_trip(monkeypatch):
    monkeypatch.setattr(security.settings, "jwt_secret_key", "s" * 32)

    token = create_access_token("user-123")

    payload = decode_access_token(token)
    assert payload["sub"] == "user-123"
    assert payload["type"] == "access"


def test_access_token_rejects_non_access_token(monkeypatch):
    import jwt

    monkeypatch.setattr(security.settings, "jwt_secret_key", "s" * 32)
    token = jwt.encode(
        {
            "sub": "user-123",
            "type": "refresh",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        },
        "s" * 32,
        algorithm=security.JWT_ALGORITHM,
    )

    with pytest.raises(jwt.InvalidTokenError):
        decode_access_token(token)


def test_access_token_requires_a_configured_secret(monkeypatch):
    monkeypatch.setattr(security.settings, "jwt_secret_key", None)

    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
        create_access_token("user-123")


def test_refresh_token_hash_is_deterministic_and_not_plaintext():
    token = "opaque-refresh-secret"

    digest = hash_refresh_token(token)

    assert digest == hash_refresh_token(token)
    assert digest != token
    assert len(digest) == 64


def test_authenticate_user_rejects_incorrect_password(monkeypatch):
    monkeypatch.setattr(security.settings, "jwt_secret_key", "s" * 32)
    db = MagicMock()
    user = SimpleNamespace(
        id=uuid.uuid4(),
        email="candidate@example.com",
        hashed_password=hash_password("correct-password"),
    )
    monkeypatch.setattr(
        auth_service.user_repository,
        "get_by_email",
        lambda _db, _email: user,
    )

    assert auth_service.authenticate_user(
        db,
        "candidate@example.com",
        "incorrect-password",
    ) is None


def test_register_user_normalizes_email_and_returns_auth_session(monkeypatch):
    monkeypatch.setattr(security.settings, "jwt_secret_key", "s" * 32)
    user_id = uuid.uuid4()
    stored_user = SimpleNamespace(
        id=user_id,
        email="candidate@example.com",
    )
    captured = {}

    def get_user(_db, email):
        captured["lookup_email"] = email
        return None

    monkeypatch.setattr(auth_service.user_repository, "get_by_email", get_user)

    def create_user(_db, email, hashed_password, account_type):
        captured["email"] = email
        captured["hashed_password"] = hashed_password
        captured["account_type"] = account_type
        return stored_user

    monkeypatch.setattr(auth_service.user_repository, "create", create_user)

    db = MagicMock()
    response = auth_service.register_user(
        db,
        UserCreate(email="Candidate@Example.com", password="secure-password"),
    )

    assert response.response.user.email == "candidate@example.com"
    assert captured["lookup_email"] == "candidate@example.com"
    assert captured["email"] == "candidate@example.com"
    assert captured["account_type"] == "student"
    assert verify_password("secure-password", captured["hashed_password"])
    assert decode_access_token(response.response.access_token)["sub"] == str(user_id)
    assert response.refresh_token
    added_refresh_record = db.add.call_args.args[0]
    assert isinstance(added_refresh_record, RefreshToken)
    assert added_refresh_record.token_hash == hash_refresh_token(response.refresh_token)
    assert added_refresh_record.token_hash != response.refresh_token
    db.commit.assert_called_once()


def test_register_user_rejects_duplicate_email(monkeypatch):
    monkeypatch.setattr(security.settings, "jwt_secret_key", "s" * 32)
    existing_user = SimpleNamespace(id=uuid.uuid4(), email="candidate@example.com")
    monkeypatch.setattr(
        auth_service.user_repository,
        "get_by_email",
        lambda _db, _email: existing_user,
    )

    with pytest.raises(ValueError, match="already exists"):
        auth_service.register_user(
            MagicMock(),
            UserCreate(email="candidate@example.com", password="secure-password"),
        )


def test_rotate_refresh_token_replaces_old_token(monkeypatch):
    monkeypatch.setattr(security.settings, "jwt_secret_key", "s" * 32)
    old_secret = "old-refresh-token"
    family_id = uuid.uuid4()
    user_id = uuid.uuid4()
    old_record = SimpleNamespace(
        user_id=user_id,
        family_id=family_id,
        revoked_at=None,
        expires_at=datetime.now(timezone.utc) + timedelta(days=2),
        replaced_by_id=None,
    )
    captured = {}

    def get_record(_db, digest):
        captured["looked_up_hash"] = digest
        return old_record

    monkeypatch.setattr(
        auth_service.refresh_token_repository,
        "get_by_hash_for_update",
        get_record,
    )
    monkeypatch.setattr(
        auth_service.refresh_token_repository,
        "add",
        lambda _db, token: captured.setdefault("replacement", token),
    )
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = SimpleNamespace(
        id=user_id, email="candidate@example.com"
    )

    result = auth_service.rotate_refresh_token(db, old_secret)

    assert result is not None
    assert result.response.user.id == user_id
    assert old_record.revoked_at is not None
    assert old_record.replaced_by_id == captured["replacement"].id
    assert captured["looked_up_hash"] == hash_refresh_token(old_secret)
    assert captured["replacement"].family_id == family_id
    assert captured["replacement"].token_hash == hash_refresh_token(result.refresh_token)
    db.commit.assert_called_once()


def test_reusing_revoked_refresh_token_revokes_its_family(monkeypatch):
    old_secret = "replayed-refresh-token"
    family_id = uuid.uuid4()
    record = SimpleNamespace(
        family_id=family_id,
        revoked_at=datetime.now(timezone.utc),
    )
    captured = {}
    monkeypatch.setattr(
        auth_service.refresh_token_repository,
        "get_by_hash_for_update",
        lambda _db, _digest: record,
    )
    monkeypatch.setattr(
        auth_service.refresh_token_repository,
        "revoke_family",
        lambda _db, family, _when: captured.setdefault("family", family),
    )
    db = MagicMock()

    assert auth_service.rotate_refresh_token(db, old_secret) is None
    assert captured["family"] == family_id
    db.commit.assert_called_once()


def test_expired_refresh_token_is_rejected_and_family_revoked(monkeypatch):
    old_secret = "expired-refresh-token"
    family_id = uuid.uuid4()
    record = SimpleNamespace(
        family_id=family_id,
        revoked_at=None,
        expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
    )
    captured = {}
    monkeypatch.setattr(
        auth_service.refresh_token_repository,
        "get_by_hash_for_update",
        lambda _db, _digest: record,
    )
    monkeypatch.setattr(
        auth_service.refresh_token_repository,
        "revoke_family",
        lambda _db, family, _when: captured.setdefault("family", family),
    )
    db = MagicMock()

    assert auth_service.rotate_refresh_token(db, old_secret) is None
    assert captured["family"] == family_id
    db.commit.assert_called_once()


def test_unknown_refresh_token_is_rejected_without_database_write(monkeypatch):
    monkeypatch.setattr(
        auth_service.refresh_token_repository,
        "get_by_hash_for_update",
        lambda _db, _digest: None,
    )
    db = MagicMock()

    assert auth_service.rotate_refresh_token(db, "unknown-token") is None
    db.commit.assert_not_called()


def test_refresh_cookie_is_httponly_and_scoped(monkeypatch):
    from fastapi import Response

    from app.api.v1 import auth as auth_api

    monkeypatch.setattr(auth_api.settings, "refresh_cookie_secure", True)
    monkeypatch.setattr(auth_api.settings, "refresh_cookie_samesite", "none")
    monkeypatch.setattr(auth_api.settings, "refresh_token_expire_days", 30)
    monkeypatch.setattr(auth_api.settings, "refresh_cookie_domain", None)
    response = Response()

    auth_api._set_refresh_cookie(response, "refresh-secret")

    cookie = response.headers["set-cookie"]
    assert "aiin_refresh_token=refresh-secret" in cookie
    assert "httponly" in cookie.lower()
    assert "secure" in cookie.lower()
    assert "samesite=none" in cookie.lower()
    assert "path=/api/v1/auth" in cookie.lower()
    assert "max-age=2592000" in cookie.lower()


def test_refresh_cookie_origin_guard_rejects_untrusted_origin(monkeypatch):
    from fastapi import Request, HTTPException

    from app.api.v1 import auth as auth_api

    monkeypatch.setattr(
        auth_api.settings,
        "cors_allowed_origins",
        "https://app.example.com",
    )
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/auth/refresh",
            "headers": [(b"origin", b"https://evil.example")],
            "query_string": b"",
            "server": ("testserver", 80),
            "client": ("testclient", 123),
            "scheme": "http",
        }
    )

    with pytest.raises(HTTPException) as exc_info:
        auth_api._validate_cookie_request_origin(request)

    assert exc_info.value.status_code == 403


def _make_request(*, origin: str, cookie: str | None = None):
    from fastapi import Request

    headers = [(b"origin", origin.encode("utf-8"))]
    if cookie:
        headers.append((b"cookie", f"aiin_refresh_token={cookie}".encode("utf-8")))
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/auth/refresh",
            "headers": headers,
            "query_string": b"",
            "server": ("testserver", 80),
            "client": ("testclient", 123),
            "scheme": "http",
        }
    )


def test_refresh_endpoint_sets_rotated_httponly_cookie(monkeypatch):
    from fastapi import Response

    from app.api.v1 import auth as auth_api
    from app.schemas.auth import AuthResponse, UserResponse
    from app.services.auth_service import AuthSession

    user = UserResponse(id=uuid.uuid4(), email="candidate@example.com")
    session = AuthSession(
        response=AuthResponse(access_token="new-access-token", user=user),
        refresh_token="new-refresh-secret",
    )
    monkeypatch.setattr(auth_api.settings, "cors_allowed_origins", "http://localhost:5173")
    monkeypatch.setattr(auth_api.settings, "refresh_cookie_secure", False)
    monkeypatch.setattr(auth_api.settings, "refresh_cookie_samesite", "lax")
    monkeypatch.setattr(
        auth_api,
        "rotate_refresh_token",
        lambda _db, raw_token: session if raw_token == "old-refresh-secret" else None,
    )

    response = Response()
    result = auth_api.refresh(
        _make_request(origin="http://localhost:5173", cookie="old-refresh-secret"),
        response,
        MagicMock(),
    )

    assert result == session.response
    cookie = response.headers["set-cookie"].lower()
    assert "aiin_refresh_token=new-refresh-secret" in cookie
    assert "httponly" in cookie


def test_refresh_endpoint_clears_cookie_when_refresh_is_invalid(monkeypatch):
    from app.api.v1 import auth as auth_api

    monkeypatch.setattr(auth_api.settings, "cors_allowed_origins", "http://localhost:5173")
    monkeypatch.setattr(auth_api, "rotate_refresh_token", lambda _db, _token: None)

    response = auth_api.refresh(
        _make_request(origin="http://localhost:5173", cookie="invalid-secret"),
        MagicMock(),
        MagicMock(),
    )

    assert response.status_code == 401
    cookie = response.headers["set-cookie"].lower()
    assert "aiin_refresh_token=" in cookie
    assert "max-age=0" in cookie or "expires=" in cookie
