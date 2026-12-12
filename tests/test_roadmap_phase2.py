import io
import json
import uuid
from types import SimpleNamespace

import fitz
from docx import Document
from openpyxl import Workbook
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.campaign import ResumeVersion
from app.models.integrations import GoogleConnection
from app.models.organization import OrganizationInvitation, OrganizationStudent
from app.models.user import User
from app.services.integration_secrets import decrypt, encrypt
from app.workers import organization_worker
from test_phase3_workflows import commerce  # noqa: F401
from test_organization_workspaces import workspaces, workspace_engine  # noqa: F401


def test_roster_import_resumes_cohort_and_program(commerce, monkeypatch):
    request, _, org, other, engine = commerce
    root = f"/organizations/{org}"
    source = "/roster-imports/source"
    workbook = Workbook()
    workbook.active.append(["Full name", "Email", "USN"])
    workbook.active.append(["Excel Student", "excel@example.com", "0017"])
    stream = io.BytesIO()
    workbook.save(stream)
    response = request("POST", root + source, "owner_a", files={"file": ("roster.xlsx", stream.getvalue())})
    assert response.status_code == 200, response.text
    assert response.json()["rows"] == [{"0": "Excel Student", "1": "excel@example.com", "2": "0017"}]

    csv = "Full name,Email,USN,Department,Graduation Year\n" + "\n".join(
        f"Student {i},new{i}@example.com,C{i:03},Computing,2027" for i in range(100)
    )
    response = request("POST", root + source, "owner_a", files={"file": ("roster.csv", csv.encode())})
    assert response.status_code == 200, response.text
    rows = [dict(zip(("display_name", "email", "student_number", "department", "graduation_year"), row.values()))
            for row in response.json()["rows"]]
    rows.append({**rows[0], "email": "duplicate@example.com"})
    payload = {"source": "csv", "rows": rows}
    preview = request("POST", root + "/roster-imports/preview", "coordinator", json=payload).json()
    assert len(preview) == 101 and preview[0]["resume"] == "Resume missing" and preview[-1]["status"] == "review"
    job = request("POST", root + "/roster-imports", "owner_a", json=payload)
    assert job.status_code == 202, job.text
    for _ in range(21):
        assert organization_worker.process_import()
    assert not organization_worker.process_import()
    result = request("GET", root + "/google/imports/" + job.json()["id"], "owner_a").json()
    assert result["status"] == "completed" and result["counts"] == {"imported": 100, "review": 1}
    assert request("GET", f"/organizations/{other}/google/imports/{job.json()['id']}", "owner_b").status_code == 404
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(OrganizationStudent).where(OrganizationStudent.source == "csv")) == 100
        assert db.scalar(select(User).where(User.email == "new0@example.com")) is None

    planning = request("GET", root + "/program-planning", "owner_a").json()
    candidate = next(row for row in planning["students"] if row["email"] == "new0@example.com")
    upload = root + f"/students/{candidate['id']}/resume-versions"
    with fitz.open() as pdf:
        pdf.new_page().insert_text((72, 72), "Python SQL service development")
        content = pdf.tobytes()
    first = request("POST", upload, "owner_a", files={"file": ("resume.pdf", content)})
    assert first.status_code == 201 and first.json()["parsing_status"] == "pending", first.text
    assert request("POST", upload, "owner_a", files={"file": ("copy.pdf", content)}).json()["id"] == first.json()["id"]
    doc = Document()
    doc.add_paragraph("Python SQL project experience")
    stream = io.BytesIO()
    doc.save(stream)
    second = request("POST", upload, "owner_a", files={"file": ("updated.docx", stream.getvalue())})
    assert second.status_code == 201 and second.json()["id"] != first.json()["id"]
    monkeypatch.setattr(organization_worker, "generate_candidate_profile", lambda _: SimpleNamespace(
        model_dump=lambda **_: {"skills": ["Python", "SQL"], "projects": [{"name": "Service"}]},
    ))
    assert organization_worker.process_profile() and organization_worker.process_profile()
    with Session(engine) as db:
        versions = db.scalars(select(ResumeVersion).where(ResumeVersion.student_record_id == uuid.UUID(candidate["id"]))).all()
        assert len(versions) == 2 and all(row.student_id is None and row.profile["projects"] for row in versions)

    cohort = request("POST", root + "/cohorts", "coordinator", json={"name": "Computing 2027", "department": "Computing", "graduation_year": 2027})
    assert cohort.status_code == 201, cohort.text
    ids = cohort.json()["member_ids"]
    assert len(ids) == 100
    review = request("POST", root + "/program-planning/review", "owner_a", json={
        "student_ids": ids, "required_skills": "Python, SQL", "max_attempts": 2,
    }).json()
    assert review["estimated_credits"] == 200
    assert next(row for row in review["students"] if row["id"] == candidate["id"])["match"]["score_percent"] == 100
    assert sum(not student["resume"] for student in review["students"]) == 99
    create = request("POST", root + "/campaigns", "owner_a", files={"file": ("jd.txt", b"Python SQL developer")},
                     data={"name": "Graduate program", "role": "Developer", "company": "Acme",
                           "participant_ids": json.dumps(ids), "max_attempts": 2})
    assert create.status_code == 201, create.text
    assert set(create.json()["participant_ids"]) == set(ids)
    assert request("POST", f"/organizations/{other}/program-planning/review", "owner_b", json={"student_ids": ids}).status_code == 422
    path = root + "/campaigns/" + create.json()["id"]
    assert request("PATCH", path, "owner_a", json={"status": "active"}).status_code == 200
    assert request("POST", path + "/invitations", "owner_a", json={"student_ids": [candidate["id"]]}).status_code == 201
    with Session(engine) as db:
        invite = db.scalar(select(OrganizationInvitation).where(OrganizationInvitation.email == candidate["email"]))
        token = decrypt(invite.encrypted_token)
    accepted = request("POST", "/auth/invitations/accept", None, json={"token": token, "password": "fixture-password"})
    assert accepted.status_code == 200, accepted.text
    with Session(engine) as db:
        assert all(row.student_id == uuid.UUID(accepted.json()["user"]["id"]) for row in db.scalars(
            select(ResumeVersion).where(ResumeVersion.student_record_id == uuid.UUID(candidate["id"]))
        ))


def test_google_roster_discovery_and_drive_import(commerce, monkeypatch):
    request, _, org, _, engine = commerce
    root = f"/organizations/{org}"
    with Session(engine) as db:
        db.add(GoogleConnection(organization_id=uuid.UUID(org), encrypted_refresh_token=encrypt("refresh")))
        db.commit()

    import httpx
    from app.services import google_imports

    def provider(req):
        if req.url.host == "forms.googleapis.com":
            if req.url.path.endswith("/responses"):
                return httpx.Response(200, json={"responses": [{
                    "respondentEmail": "form-student@example.com",
                    "answers": {
                        "name": {"textAnswers": {"answers": [{"value": "Form Student"}]}},
                        "cv": {"fileUploadAnswers": {"answers": [{"fileId": "driveFileId1234"}]}},
                    },
                }]})
            return httpx.Response(200, json={"linkedSheetId": "testSheetId1234", "items": [
                {"title": "Full name", "questionItem": {"question": {"questionId": "name"}}},
                {"title": "Resume", "questionItem": {"question": {"questionId": "cv"}}},
            ]})
        if req.url.host == "sheets.googleapis.com":
            if "/values/" in req.url.path:
                return httpx.Response(200, json={"values": [["Full name", "Email", "Resume"],
                    ["Drive Student", "drive-student@example.com", "driveFileId1234"]]})
            return httpx.Response(200, json={"sheets": [{"properties": {"title": "Roster", "gridProperties": {"rowCount": 1000, "columnCount": 10}}}]})
        if req.url.path.endswith("/files"):
            return httpx.Response(200, json={"files": [{"id": "testSheetId1234", "name": "Placement roster",
                "mimeType": "application/vnd.google-apps.spreadsheet"}]})
        if req.url.params.get("alt") == "media":
            return httpx.Response(200, content=b"Python services and SQL projects.")
        return httpx.Response(200, json={"name": "cv.txt", "mimeType": "text/plain", "size": "33"})

    def gateway(_self, _token):
        _self.client = httpx.Client(transport=httpx.MockTransport(provider))

    monkeypatch.setattr(google_imports.GoogleImportGateway, "__init__", gateway)
    monkeypatch.setattr("app.api.v1.roster_imports.token_request", lambda **_: {"access_token": "fake"})
    monkeypatch.setattr(organization_worker, "token_request", lambda **_: {"access_token": "fake"})
    sources = request("GET", root + "/google/sources", "owner_a").json()
    assert sources["items"][0]["name"] == "Placement roster"
    table = request("GET", root + "/google/source", "owner_a", params={
        "source": "sheets", "reference": "https://docs.google.com/spreadsheets/d/testSheetId1234/edit",
    }).json()
    assert table["tab"] == "Roster"
    form = request("GET", root + "/google/source", "owner_a", params={
        "source": "forms", "reference": "https://docs.google.com/forms/d/testFormId1234/edit",
    }).json()
    assert form["linked_sheet"] == "testSheetId1234"
    assert form["rows"] == [{"respondentEmail": "form-student@example.com", "name": "Form Student", "cv": "driveFileId1234"}]
    values = table["rows"][0]
    job = request("POST", root + "/roster-imports", "owner_a", json={
        "source": "sheets", "rows": [{"display_name": values["0"], "email": values["1"], "resume": values["2"]}],
    })
    assert job.status_code == 202 and organization_worker.process_import()
    with Session(engine) as db:
        record = db.scalar(select(OrganizationStudent).where(OrganizationStudent.email == "drive-student@example.com"))
        resume = db.scalar(select(ResumeVersion).where(ResumeVersion.student_record_id == record.id))
        assert record.user_id is None and resume.parsing_status == "pending"
