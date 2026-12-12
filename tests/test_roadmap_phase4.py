import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.campaign import CampaignAttempt, Invitation
from app.models.interview_event import InterviewEvent
from app.models.interview_session import InterviewSession
from app.models.organization import OrganizationStudent
from app.models.report import Report
from app.services.billing import aware, now_utc
from app.services.integration_secrets import decrypt
from app.services.interview_runtime.question_selector import grounded_followup, repeated_question
from app.workers import organization_worker
from test_organization_workspaces import workspace_engine, workspaces  # noqa: F401
from test_phase3_workflows import commerce, configure_policy, make_campaign, upload_version  # noqa: F401
from test_roadmap_phase3 import future_payload, round_mail  # noqa: F401


def test_staff_dashboard_flags_overdue_and_incomplete_and_keeps_tenant_scope(commerce):
    request, ids, first, other, engine = commerce
    base, token = make_campaign(request, ids, first, engine)
    configure_policy(request, first, mode="payg", monthly_limit_paise=600, hold_paise=100)
    version = upload_version(request, first, "student_a", "candidate.txt", b"Built Python projects.")
    start = request("POST", "/student/invitations/start", "student_a", json={
        "token": token, "resume_version_id": version["id"], "request_id": str(uuid.uuid4()), "consent": True,
    })
    assert start.status_code == 200, start.text
    session_id = uuid.UUID(start.json()["session_id"])
    assert request("POST", base + "/invitations", "owner_a", json={
        "student_ids": [str(ids["other_student_a"])],
    }).status_code == 201
    with Session(engine) as db:
        record = db.scalar(select(OrganizationStudent).where(
            OrganizationStudent.organization_id == uuid.UUID(first), OrganizationStudent.user_id == ids["student_a"],
        ))
        record.department, record.graduation_year = "Computing", 2027
        record_id = record.id
        overdue = db.scalar(select(Invitation).where(Invitation.student_id == ids["other_student_a"]))
        overdue.expires_at = now_utc() - timedelta(days=1)
        overdue_id = overdue.id
        attempt = db.scalar(select(CampaignAttempt).where(CampaignAttempt.session_id == session_id))
        attempt_id = attempt.id
        db.add_all(InterviewEvent(
            interview_session_id=session_id, kind="speech.stt", detail={"first_final_ms": millis},
        ) for millis in (250, 500, 1000))
        db.commit()

    path = f"/organizations/{first}"
    overview = request("GET", path + "/operations-summary", "interviewer")
    assert overview.status_code == 200, overview.text
    data = overview.json()
    assert data["active_programs"] == 1
    assert data["overdue"][0]["invitation_id"] == str(overdue_id)
    assert data["incomplete"][0]["attempt_id"] == str(attempt_id)
    assert data["average_score"] is None
    assert request("GET", path + "/operations-summary", "owner_b").status_code == 404
    assert request("GET", path + "/operations-summary", "viewer").status_code == 403
    assert request("GET", f"/organizations/{other}/operations-summary", "owner_b").json()["overdue"] == []

    roster = request("GET", path + "/students", "coordinator", params={"department": "Computing", "graduation_year": 2027}).json()
    assert len(roster["items"]) == 1 and roster["items"][0]["id"] == str(record_id)
    history = request("GET", f"{path}/students/{record_id}/participation", "coordinator").json()
    assert history["attempts"][0]["attempt_id"] == str(attempt_id)
    resume = f"{path}/students/{record_id}/resume-versions/{version['id']}/download"
    assert request("GET", resume, "coordinator").content == b"Built Python projects."
    assert request("GET", resume, "owner_b").status_code == 404
    student_history = request("GET", f"/student/organizations/{first}/report-history", "student_a").json()
    assert student_history["items"][0]["id"] == str(session_id)
    assert request("GET", f"/student/organizations/{first}/report-history", "other_student_a").json()["items"] == []
    voice = request("GET", "/platform/operations", "platform").json()["voice_latency"]
    assert {"metric": "STT first final", "count": 3, "p50_ms": 500, "p95_ms": 1000} in voice


def test_repeated_and_unrelated_questions_are_rejected():
    text = "How would you test a database transaction after a failure?"
    assert repeated_question("How would you test a database transaction after a FAILURE!", [text])
    assert not repeated_question("How would you choose an index for a table?", [text])
    question = {"question": text, "expected_topics": ["rollback", "database isolation"]}
    assert grounded_followup("Which rollback check would you write?", question, "I would inspect the transaction log.")
    assert not grounded_followup("Describe the role of recursion in a binary tree.", question, "I would inspect the transaction log.")


def test_round_comparisons_count_shared_reports_only(commerce, round_mail):
    request, ids, organization, _, engine = commerce
    clock, _ = round_mail
    base, _ = make_campaign(request, ids, organization, engine)
    configure_policy(request, organization, mode="payg", monthly_limit_paise=1000, hold_paise=100)
    version = upload_version(request, organization, "student_a", "resume.txt", b"Python project experience.")
    student = request("GET", f"/organizations/{organization}/program-planning", "owner_a").json()["students"]
    student_id = next(row["id"] for row in student if row["email"] == "student_a@example.com")
    with Session(engine) as db:
        db.get(OrganizationStudent, uuid.UUID(student_id)).department = "Computer Science"
        db.commit()
    payload = future_payload(clock, [student_id], cadence="weekly", round_count=2)
    schedule = request("POST", base + "/schedules", "owner_a", json=payload)
    assert schedule.status_code == 201, schedule.text
    reports = []
    for index, score in enumerate((60, 80)):
        clock[0] += timedelta(days=1 if index == 0 else 7)
        if index:
            assert organization_worker.process_due_round()  # Close the first window.
        assert organization_worker.process_due_round()
        with Session(engine) as db:
            invitation = db.scalar(select(Invitation).where(
                Invitation.student_record_id == uuid.UUID(student_id), Invitation.encrypted_token.is_not(None),
            ))
            token = decrypt(invitation.encrypted_token)
        result = request("POST", "/student/invitations/start", "student_a", json={
            "token": token, "resume_version_id": version["id"], "request_id": str(uuid.uuid4()), "consent": True,
        })
        assert result.status_code == 200, result.text
        with Session(engine) as db:
            session = db.get(InterviewSession, uuid.UUID(result.json()["session_id"]))
            session.status, session.completed_at = "COMPLETED", aware(clock[0])
            report = Report(interview_session_id=session.id, overall_score=score, report_json={
                "overall_score": score, "report_status": "COMPLETED",
            }, organization_released_at=aware(clock[0]) if index == 0 else None)
            db.add(report)
            db.flush()
            reports.append(report.id)
            db.commit()

    results = request("GET", base + "/outcomes", "interviewer").json()
    assert results["breakdown"]["comparison"] == [] and results["average_score"] == 60
    with Session(engine) as db:
        db.get(Report, reports[-1]).organization_released_at = aware(clock[0])
        db.commit()
    results = request("GET", base + "/outcomes", "interviewer").json()
    assert results["average_score"] == 70
    assert results["breakdown"]["students"][0]["student_id"] == str(ids["student_a"])
    assert results["breakdown"]["comparison"][0]["change"] == 20
    assert [item["average_score"] for item in results["breakdown"]["rounds"]] == [60, 80]
