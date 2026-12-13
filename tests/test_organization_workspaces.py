import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from cryptography.fernet import Fernet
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
from app.models.organization import OrganizationAuditEvent, OrganizationInvitation, OrganizationStudent, PlatformAdministrator, ResumeSupportGrant
from app.models.user import User
from app.services.integration_secrets import decrypt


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
        headers = options.pop("headers", {})
        if name is not None:
            headers = {"Authorization": f"Bearer {create_access_token(str(ids[name]))}", **headers}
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


def seed_existing_session(engine, user_id, organization=None):
    session_id = uuid.uuid4()
    with Session(engine) as db:
        db.add(InterviewSession(
            id=session_id, user_id=user_id, planned_duration_minutes=10, difficulty=InterviewDifficulty.EASY,
            organization_id=uuid.UUID(organization) if organization else None,
        ))
        db.commit()
    return str(session_id)


def test_self_service_signup_codes_and_read_only_account_search(workspaces, monkeypatch):
    request, ids, _, _, engine = workspaces
    monkeypatch.setattr(settings, "integration_encryption_key", Fernet.generate_key().decode())

    def register(path, fields, label, status=201):
        response = request("POST", path, "platform", json=fields)
        assert response.status_code == status, response.text
        if status == 201:
            data = response.json()
            ids[label] = uuid.UUID(data["user"]["id"])
        return response.json()

    email = "owner-self@example.com"
    start = request("POST", "/auth/register/organization", None, json={
        "email": email, "organization_name": "Open Campus", "organization_kind": "academic",
        "website": "https://campus.example.com", "institution_details": "Placement office",
    })
    assert start.status_code == 202, start.text
    with Session(engine) as db:
        assert db.scalar(select(User.id).where(User.email == email)) is None
        invitation = db.scalar(select(OrganizationInvitation).where(OrganizationInvitation.email == email))
        assert invitation.organization_id is None
        token = decrypt(invitation.encrypted_token)
        assert invitation.token_digest != token
    result = request("POST", "/auth/invitations/accept", None, json={"token": token, "password": "fixture-password"})
    assert result.status_code == 200, result.text
    owner = result.json()
    assert request("POST", "/auth/invitations/accept", None, json={"token": token, "password": "other-password"}).status_code == 404
    ids["new_owner"] = uuid.UUID(owner["user"]["id"])
    assert owner["user"]["account_type"] == "organization"
    owner_access = request("GET", "/workspaces", "new_owner").json()
    assert not owner_access["platform_admin"]
    workspace, = owner_access["organizations"]
    assert workspace["role"] == "owner" and owner["destination"] == f"/organization/{workspace['slug']}"
    assert workspace["website"] == "https://campus.example.com/" and workspace["institution_details"] == "Placement office"
    org_id = workspace["id"]
    code_url = f"/organizations/{org_id}/student-join-code"
    join_url = "/student/organizations/join"
    payload = {"planned_duration_minutes": 10, "difficulty": "EASY"}
    assert request("POST", "/interview-sessions/", "new_owner", json=payload).status_code == 403
    assert request("POST", code_url, "platform").status_code == 404
    issued = request("POST", code_url, "new_owner").json()
    code = issued["code"]
    assert request("GET", code_url, "new_owner").json() == {"expires_at": issued["expires_at"]}

    student_fields = {"email": "student-self@example.com", "password": "fixture-password", "display_name": "Riya Shah"}
    register("/auth/register", {**student_fields, "join_code": "00000-00000-00000-00000"}, "new_student", 404)
    register("/auth/register", student_fields, "new_student", 403)
    signup = register("/auth/register", {**student_fields, "join_code": code}, "new_student")
    assert signup["user"]["account_type"] == "student"
    assert request("POST", "/interview-sessions/", "new_student", json=payload).status_code == 403
    assert request("POST", f"/organizations/{org_id}/members", "new_owner", json={
        "user_id": signup["user"]["id"], "role": "student",
    }).status_code == 422
    assert request("POST", join_url, "new_owner", json={"code": code}).status_code == 403
    assert request("POST", join_url, "new_student", json={"code": code.lower()}).json()["id"] == org_id
    assert request("POST", join_url, "new_student", json={"code": code}).status_code == 200
    assert request("GET", f"/organizations/{org_id}/students", "new_owner", params={"q": "shah"}).json()["items"][0]["display_name"] == "Riya Shah"
    assert request("POST", "/interview-sessions/", "new_student", json={**payload, "organization_id": org_id}).status_code == 403
    assert request("POST", "/interview-sessions/", "new_student", json=payload).status_code == 403
    assert not request("GET", "/workspaces", "new_student").json()["can_start_personal_interview"]
    assert request("GET", code_url, "new_student").status_code == 404

    next_code = request("POST", code_url, "new_owner").json()["code"]
    second_fields = {"email": "student-second@example.com", "password": "fixture-password"}
    register("/auth/register", {**second_fields, "join_code": code}, "second", 404)
    second = register("/auth/register", {**second_fields, "join_code": next_code}, "second")
    assert second["workspace_slug"] == workspace["slug"]
    assert request("DELETE", code_url, "new_owner").status_code == 204
    assert request("POST", join_url, "new_student", json={"code": next_code}).status_code == 404
    assert request("GET", f"/student/organizations/{org_id}/dashboard", "new_student").status_code == 200
    assert request("PATCH", f"/organizations/{org_id}/members/{ids['new_student']}", "new_owner", json={"active": False}).status_code == 200
    replacement = request("POST", code_url, "new_owner").json()["code"]
    assert request("POST", join_url, "new_student", json={"code": replacement}).status_code == 409
    assert request("POST", "/interview-sessions/", "new_student", json=payload).status_code == 403

    accounts = "/platform/accounts"
    assert request("GET", accounts, "new_owner").status_code == 403
    assert request("GET", accounts, "new_student").status_code == 403
    account, = request("GET", accounts, "platform", params={"q": "OWNER-SELF@EXAMPLE.COM"}).json()
    assert {key: account[key] for key in owner["user"]} == owner["user"]
    assert account["workspaces"] == [{"id": org_id, "name": "Open Campus", "role": "owner"}]
    assert account["created_at"]
    student_account, = request("GET", accounts, "platform", params={"q": second["user"]["id"]}).json()
    assert {key: student_account[key] for key in second["user"]} == second["user"]
    assert request("GET", accounts, "platform", params={"q": "Riya Shah", "account_type": "organization"}).json() == []
    named_accounts = request("GET", accounts, "platform", params={"q": "Riya Shah", "account_type": "student"}).json()
    assert str(ids["new_student"]) in {row["id"] for row in named_accounts}
    assert all(row["account_type"] == "student" for row in named_accounts)
    assert request("POST", accounts, "platform", json={}).status_code == 405
    with Session(engine) as db:
        events = db.scalars(select(OrganizationAuditEvent.action).where(
            OrganizationAuditEvent.organization_id == uuid.UUID(org_id),
        )).all()
        assert events.count("membership.joined_by_code") == 2


def test_student_roster_search_detail_and_academic_permissions(workspaces):
    request, ids, organization, other_organization, _ = workspaces
    base = f"/organizations/{organization}"
    student_id = ids["student_a"]
    member = f"{base}/members/{student_id}"
    record = f"{base}/students/{student_id}"
    other_record = f"/organizations/{other_organization}/students/{student_id}"
    original_elsewhere = request("GET", other_record, "owner_b").json()
    fields = {
        "display_name": "Ananya Rao", "student_number": "1AB24CS015",
        "department": "Computer Science", "semester": 4, "year_of_study": 2,
    }
    assert request("PATCH", member, "coordinator", json=fields).status_code == 403
    assert request("PATCH", f"/student/organizations/{organization}/profile", "student_a", json={"semester": 5}).status_code == 422
    assert request("PATCH", member, "owner_a", json={**fields, "semester": 0}).status_code == 422
    assert request("PATCH", member, "owner_a", json=fields).status_code == 200
    assert request("GET", "/platform/students", "owner_a").status_code == 403
    student_directory = request("GET", "/platform/students", "platform", params={"q": "1ab24cs015"})
    assert student_directory.status_code == 200, student_directory.text
    assert student_directory.headers["Cache-Control"] == "private, no-store"
    student_result, = student_directory.json()
    assert student_result["organization_name"] == "Institution a"
    assert student_result["email"] == "student_a@example.com"
    assert student_result["semester"] == 4
    assert request("PATCH", f"/student/organizations/{organization}/profile", "student_a", json={
        "skills": "Python", "education": "BE Computer Science",
    }).status_code == 200

    for term in ("anANYA", "24cs015"):
        page = request("GET", f"{base}/students", "coordinator", params={"q": term}).json()
        assert [row["user_id"] for row in page["items"]] == [str(student_id)]
        assert page["items"][0]["semester"] == 4
        assert page["next_offset"] is None
    assert request("GET", f"{base}/students", "owner_a", params={"q": "%"}).json()["items"] == []
    first = request("GET", f"{base}/students", "owner_a", params={"limit": 1}).json()
    assert first["next_offset"] == 1 and len(first["items"]) == 1
    second = request("GET", f"{base}/students", "owner_a", params={"offset": first["next_offset"], "limit": 1}).json()
    assert second["next_offset"] is None and second["items"][0]["user_id"] != first["items"][0]["user_id"]

    data = request("GET", record, "coordinator").json()
    assert {key: data[key] for key in fields} == fields
    assert data["enrolled_at"] and data["skills"] == "Python"
    assert request("GET", record, "owner_b").status_code == 404
    assert request("GET", record, "viewer").status_code == 403
    assert request("GET", record, "platform").status_code == 404
    assert request("GET", f"{base}/students/{ids['owner_a']}", "owner_a").status_code == 404
    assert request("GET", other_record, "owner_b").json() == original_elsewhere
    assert request("PATCH", member, "owner_a", json={"semester": None}).status_code == 200
    student = request("GET", f"/student/organizations/{organization}/dashboard", "student_a").json()["profile"]
    assert student["semester"] is None and student["year_of_study"] == 2


def test_platform_can_remove_restore_and_reactivate_a_workspace(workspaces):
    request, ids, organization, other_organization, engine = workspaces
    session_id = seed_existing_session(engine, ids["student_a"], organization)
    directory = "/platform/organizations"
    assert request("GET", directory, "owner_a").status_code == 403
    catalog = request("GET", directory, "platform")
    assert catalog.status_code == 200, catalog.text
    assert catalog.headers["Cache-Control"] == "private, no-store"
    entry = next(row for row in catalog.json() if row["id"] == organization)
    assert entry["owner_emails"] == ["owner_a@example.com"]
    assert entry["active_student_count"] == 2
    assert entry["created_at"]
    resource = f"{directory}/{organization}"
    workspace = f"/organizations/{organization}/dashboard"
    student_report = f"/interview-sessions/{session_id}"
    assert request("DELETE", resource, "owner_a").status_code == 403
    assert request("DELETE", resource, "platform").status_code == 204
    assert request("DELETE", resource, "platform").status_code == 204
    assert [row["id"] for row in request("GET", directory, "platform").json()] == [other_organization]
    all_rows = request("GET", directory + "?include_deleted=true", "platform").json()
    deleted = next(row for row in all_rows if row["id"] == organization)
    assert deleted["deleted_at"] and deleted["active"] is False
    assert deleted["owner_emails"] == ["owner_a@example.com"]
    assert request("GET", workspace, "owner_a").status_code == 404
    assert request("GET", student_report, "student_a").status_code == 404
    assert request("PATCH", resource, "platform", json={"active": True}).status_code == 404

    assert request("POST", resource + "/restore", "owner_a").status_code == 403
    restored = request("POST", resource + "/restore", "platform").json()
    assert restored["deleted_at"] is None and restored["active"] is False
    assert request("GET", workspace, "owner_a").status_code == 404
    assert request("PATCH", resource, "platform", json={"active": True}).status_code == 200
    assert request("GET", workspace, "owner_a").status_code == 200
    assert request("GET", student_report, "student_a").status_code == 200
    with Session(engine) as db:
        events = db.scalars(select(OrganizationAuditEvent.action).where(
            OrganizationAuditEvent.organization_id == uuid.UUID(organization),
        )).all()
        assert events.count("organization.deleted") == 1
        assert events.count("organization.restored") == 1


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
    attempt = seed_existing_session(engine, ids["student_a"], a)
    personal = seed_existing_session(engine, ids["student_a"])
    seed_existing_session(engine, ids["student_b"], b)
    payload = {"planned_duration_minutes": 10, "difficulty": "EASY"}
    assert request("POST", "/interview-sessions/", "student_a", json=payload).status_code == 403
    assert request("POST", "/interview-sessions/", "student_a", json={**payload, "organization_id": a}).status_code == 403
    for session in (attempt, personal):
        for operation in ("start", "begin", "finish"):
            response = request("POST", f"/interview-sessions/{session}/{operation}", "student_a")
            assert response.status_code == 403, response.text
    assert request("POST", "/interview-sessions/", "owner_a", json=payload).status_code == 201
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
