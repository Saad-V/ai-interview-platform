import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from sqlalchemy.schema import CreateSchema, DropSchema

from app.core.enums import InterviewDifficulty
from app.core.security import create_access_token, settings
from app.db.base import Base
from app.db.dependencies import get_db
from app.main import app
from app.models.interview_session import InterviewSession
from app.models.organization import OrganizationAuditEvent, PlatformAdministrator, ResumeSupportGrant
from app.models.user import User


@compiles(JSONB, "sqlite")
def compile_jsonb_for_isolation_tests(element, compiler, **kwargs):
    return "JSON"


@pytest.fixture
def workspace_engine():
    postgres_url = os.getenv("WORKSPACE_TEST_POSTGRES_URL")
    if postgres_url:
        schema = f"workspace_test_{uuid.uuid4().hex}"
        control = create_engine(postgres_url)
        engine = create_engine(postgres_url, connect_args={"options": f"-csearch_path={schema}"})
        with control.begin() as connection:
            connection.execute(CreateSchema(schema))
        try:
            yield engine
        finally:
            engine.dispose()
            with control.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True))
            control.dispose()
        return

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def enforce_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def workspaces(workspace_engine, tmp_path, monkeypatch):
    engine = workspace_engine
    Base.metadata.create_all(engine)
    names = [
        "platform", "other_platform", "owner_a", "owner_b", "student_a",
        "other_student_a", "student_b", "viewer", "coordinator", "interviewer", "administrator",
    ]
    ids = {name: uuid.uuid4() for name in names}
    with Session(engine) as db:
        db.add_all(User(id=user_id, email=f"{name}@example.com", hashed_password="test") for name, user_id in ids.items())
        db.commit()
        db.add_all(PlatformAdministrator(user_id=ids[name]) for name in ["platform", "other_platform"])
        db.commit()

    def database():
        with Session(engine) as db:
            yield db

    monkeypatch.setattr(settings, "jwt_secret_key", "phase-two-test-secret-with-at-least-32-characters")
    monkeypatch.setattr("app.utils.file_storage.STORAGE_ROOT", tmp_path)
    app.dependency_overrides[get_db] = database
    client = TestClient(app)

    def request(method, path, name, **options):
        token = create_access_token(str(ids[name]))
        headers = {"Authorization": f"Bearer {token}", **options.pop("headers", {})}
        return client.request(method, f"/api/v1{path}", headers=headers, **options)

    def create_org(suffix):
        response = request("POST", "/platform/organizations", "platform", json={
            "name": f"Institution {suffix}", "slug": f"institution-{suffix}",
            "kind": "academic", "owner_user_id": str(ids[f"owner_{suffix}"]),
        })
        assert response.status_code == 201, response.text
        organization_id = response.json()["id"]
        response = request("PATCH", f"/platform/organizations/{organization_id}", "platform", json={"practice_enabled": True})
        assert response.status_code == 200, response.text
        return organization_id

    try:
        a, b = create_org("a"), create_org("b")
        members = {
            a: ("owner_a", {
                "student_a": "student", "other_student_a": "student", "viewer": "viewer",
                "coordinator": "coordinator", "interviewer": "interviewer", "administrator": "administrator",
            }),
            b: ("owner_b", {"student_b": "student", "student_a": "student"}),
        }
        for organization_id, (owner, users) in members.items():
            for index, (name, role) in enumerate(users.items()):
                response = request("POST", f"/organizations/{organization_id}/members", owner, json={
                    "user_id": str(ids[name]), "role": role,
                    "student_number": str(index) if role == "student" else None,
                })
                assert response.status_code == 201, response.text
        yield request, ids, a, b, engine
    finally:
        client.close()
        app.dependency_overrides.pop(get_db)


def create_session(request, name, organization=None):
    response = request("POST", "/interview-sessions/", name, json={
        "planned_duration_minutes": 10, "difficulty": "EASY", "organization_id": organization,
    })
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_two_organizations_permissions_and_profile_isolation(workspaces):
    request, ids, a, b, engine = workspaces
    assert request("GET", "/platform/dashboard", "student_a").status_code == 403
    assert request("GET", "/platform/dashboard", "platform").json()["organizations"] == 2
    assert request("GET", f"/organizations/{a}/dashboard", "platform").status_code == 404
    assert request("GET", f"/organizations/{b}/members", "owner_a").status_code == 404
    assert request("GET", f"/organizations/{a}/dashboard", "viewer").status_code == 200
    assert request("GET", f"/organizations/{a}/dashboard", "interviewer").status_code == 200
    assert request("GET", f"/organizations/{a}/members", "interviewer").status_code == 403
    assert request("GET", f"/organizations/{a}/members", "viewer").status_code == 403
    roster = request("GET", f"/organizations/{a}/members", "coordinator")
    assert [item["role"] for item in roster.json()] == ["student", "student"]
    escalation = {"user_id": str(ids["student_b"]), "role": "administrator"}
    assert request("POST", f"/organizations/{a}/members", "coordinator", json=escalation).status_code == 403
    assert request("POST", f"/organizations/{a}/members", "administrator", json=escalation).status_code == 403
    assert request("PATCH", f"/organizations/{a}/members/{ids['owner_a']}", "administrator", json={"active": False}).status_code == 403

    profile = f"/student/organizations/{a}/profile"
    assert request("PATCH", profile, "student_a", json={"display_name": "Ada"}).status_code == 200
    assert request("PATCH", profile, "student_a", json={"student_number": "forged"}).status_code == 422
    assert request("PATCH", profile, "student_b", json={"display_name": "Wrong tenant"}).status_code == 404
    assert request("GET", f"/student/organizations/{b}/dashboard", "student_a").json()["profile"]["display_name"] is None
    assert len(request("GET", "/workspaces", "student_a").json()["organizations"]) == 2
    with Session(engine) as db:
        db.add(InterviewSession(
            difficulty=InterviewDifficulty.EASY, planned_duration_minutes=10,
            organization_id=uuid.UUID(a), user_id=ids["student_b"],
        ))
        with pytest.raises(IntegrityError):
            db.commit()


def test_student_interviews_documents_and_audited_support(workspaces):
    request, ids, a, b, engine = workspaces
    attempt = create_session(request, "student_a", a)
    personal = create_session(request, "student_a")
    create_session(request, "student_b", b)
    assert request("GET", f"/organizations/{a}/dashboard", "owner_a").json()["interviews"] == 1
    assert request("GET", f"/student/organizations/{b}/dashboard", "student_a").json()["interviews"] == 0
    assert request("GET", f"/interview-sessions/{attempt}", "other_student_a").status_code == 404
    assert request("GET", f"/interview-sessions/{attempt}/turns", "owner_a").status_code == 404

    original = b"first resume"
    for kind in ("resume", "job-description"):
        upload = f"/interview-sessions/{attempt}/{kind}"
        response = request("POST", upload, "student_a", files={"file": ("original.txt", original, "text/plain")})
        assert response.status_code == 201, response.text
        assert request("POST", upload, "student_a", files={"file": ("another.txt", b"replacement", "text/plain")}).status_code == 409
        assert request("POST", upload, "student_b", files={"file": ("other.txt", b"wrong", "text/plain")}).status_code == 404
        download = f"/interview-sessions/{attempt}/documents/{kind}"
        owned = request("GET", download, "student_a")
        assert owned.content == original
        assert owned.headers["cache-control"] == "private, no-store"
        assert request("GET", download, "platform").status_code == 404

    resumes = request("GET", f"/student/organizations/{a}/resumes", "student_a").json()
    assert len(resumes) == 1
    assert "storage_path" not in resumes[0]
    resume_id = resumes[0]["id"]
    grants = f"/organizations/{a}/resumes/{resume_id}/support-grants"
    approval = {"administrator_user_id": str(ids["platform"]), "purpose": "Resolve a resume import support ticket"}
    assert request("POST", grants, "administrator", json=approval).status_code == 403
    assert request("POST", f"/organizations/{b}/resumes/{resume_id}/support-grants", "owner_b", json=approval).status_code == 404
    grant = request("POST", grants, "owner_a", json=approval)
    assert grant.status_code == 201, grant.text
    grant_id = grant.json()["id"]
    support_path = f"/platform/resume-support/{grant_id}"
    assert request("GET", support_path, "other_platform").status_code == 404
    assert request("GET", support_path, "platform").content == original
    assert request("DELETE", f"{grants}/{grant_id}", "owner_a").status_code == 204
    assert request("GET", support_path, "platform").status_code == 404

    expired = request("POST", grants, "owner_a", json=approval).json()["id"]
    with Session(engine) as db:
        events = select(OrganizationAuditEvent.action).where(
            OrganizationAuditEvent.resource_id == uuid.UUID(grant_id),
        ).order_by(OrganizationAuditEvent.created_at)
        assert db.scalars(events).all() == [
            "resume_support.granted", "resume_support.downloaded", "resume_support.revoked",
        ]
        db.get(ResumeSupportGrant, uuid.UUID(expired)).expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    assert request("GET", f"/platform/resume-support/{expired}", "platform").status_code == 404

    assert request("PATCH", f"/organizations/{a}/members/{ids['student_a']}", "owner_a", json={"active": False}).status_code == 200
    assert request("GET", f"/interview-sessions/{attempt}", "student_a").status_code == 404
    assert request("GET", f"/interview-sessions/{personal}", "student_a").status_code == 200
    assert request("PATCH", f"/platform/organizations/{b}", "platform", json={"active": False}).status_code == 200
    assert request("GET", f"/student/organizations/{b}/dashboard", "student_b").status_code == 404
