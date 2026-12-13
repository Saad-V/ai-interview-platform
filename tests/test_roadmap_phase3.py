import base64
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.campaign import CampaignAttempt, Invitation
from app.models.commerce import AttemptBilling
from app.models.organization import OrganizationInvitation, OrganizationStudent
from app.models.scheduling import ProgramOccurrence, RoundCapacity
from app.services.billing import aware, now_utc, payg_committed
from app.services.campaigns import save_resume_version
from app.workers import organization_worker
from test_organization_workspaces import workspace_engine, workspaces  # noqa: F401
from test_phase3_workflows import commerce, configure_policy, make_campaign, signed_event  # noqa: F401


@pytest.fixture
def round_mail(monkeypatch):
    monkeypatch.setattr(settings, "public_app_url", "https://interviews.example.com")
    monkeypatch.setattr(settings, "resend_api_key", "mock-server-token")
    monkeypatch.setattr(settings, "resend_from_email", "interviews@example.com")
    clock = [now_utc().replace(second=0, microsecond=0)]
    for module in ("api.v1.program_rounds", "services.program_rounds", "services.campaigns",
                   "services.identity_invitations", "services.round_capacity", "workers.organization_worker"):
        monkeypatch.setattr(f"app.{module}.now_utc", lambda: aware(clock[0]))
    messages = []

    def send(message, *, idempotency_key):
        messages.append(message)
        return "sent", str(uuid.uuid4())

    monkeypatch.setattr(organization_worker, "send_resend", send)
    return clock, messages


def buy_credits(request, organization_id, credits):
    configure_policy(request, organization_id, mode="credits")
    offer = request("POST", "/platform/billing/offers", "platform", json={
        "name": "Six months", "months": 6, "credits": credits, "price_paise": 10000,
    }).json()
    checkout = request("POST", f"/organizations/{organization_id}/billing/checkouts", "owner_a", json={
        "offer_id": offer["id"], "request_id": str(uuid.uuid4()),
    }).json()
    result = signed_event(request, "payment.captured", {
        "id": "pay_scheduled_rounds", "order_id": checkout["provider_order_id"], "amount": 10000,
        "currency": "INR", "status": "captured",
    })
    assert result.status_code == 200, result.text


def invitation_token(message, path):
    url = next(line for line in message["text"].splitlines() if f"{path}#" in line)
    return urlsplit(url[url.index("https://"):]).fragment


def future_payload(clock, participants, **overrides):
    return {
        "request_id": str(uuid.uuid4()), "cadence": "once", "timezone": "UTC", "participant_ids": participants,
        "first_at": (clock[0] + timedelta(days=1)).replace(tzinfo=None).isoformat(),
        "overrides": {"max_attempts": 1},
        **overrides,
    }


def test_four_fortnightly_rounds_deliver_to_100_students_and_link_imported_resume(commerce, round_mail):
    request, ids, organization_id, other, engine = commerce
    clock, messages = round_mail
    base, legacy = make_campaign(request, ids, organization_id, engine)
    organization = uuid.UUID(organization_id)
    roster = [OrganizationStudent(
        id=uuid.uuid4(), organization_id=organization, email=f"round-student-{index}@example.com",
        display_name=f"Round Student {index}", department="Computer Science", source="csv",
    ) for index in range(100)]
    target_email, student_id = roster[0].email, roster[0].id
    payload = future_payload(clock, [str(record.id) for record in roster],
                             cadence="fortnightly", round_count=4, release_lead_minutes=60)
    with Session(engine) as db:
        db.add_all(roster)
        db.flush()
        resume, _ = save_resume_version(db, organization, None, "student.txt", b"Python and SQL development experience.",
                                        "roster", record=roster[0])
        resume_id = str(resume.id)
        db.commit()
    preview = request("POST", base + "/schedules/preview", "coordinator", json=payload).json()
    assert preview["capacity"] == 400 and not preview["available"]
    buy_credits(request, organization_id, 400)
    preview = request("POST", base + "/schedules/preview", "coordinator", json=payload).json()
    assert preview["capacity"] == 400 and preview["available"]
    assert request("GET", f"/organizations/{organization_id}/billing", "owner_a").json()["credits_available"] == 400

    created = request("POST", base + "/schedules", "coordinator", json=payload)
    assert created.status_code == 201, created.text
    schedule = created.json()["id"]
    assert request("POST", base + "/schedules", "coordinator", json=payload).json()["id"] == schedule
    assert request("POST", base + "/schedules", "coordinator", json={**payload, "round_count": 3}).status_code == 409
    assert request("GET", base.replace(organization_id, other, 1) + "/rounds", "owner_b").status_code == 404
    billing = request("GET", f"/organizations/{organization_id}/billing", "owner_a").json()
    assert (billing["credits_available"], billing["credits_held_for_rounds"], billing["credits_consumed"]) == (0, 400, 0)
    rounds = request("GET", base + "/rounds", "coordinator").json()["rounds"]
    assert len(rounds) == 4 and not any(round["generated"] for round in rounds)
    assert not organization_worker.process_due_round()
    assert organization_worker.process_email()
    assert legacy in messages.pop()["text"]

    first_release = datetime.fromisoformat(rounds[0]["release_at"])
    first_tokens = []
    for index in range(4):
        clock[0] = first_release + timedelta(days=14 * index) - timedelta(seconds=1)
        if index:
            assert organization_worker.process_due_round()  # Expire the previous round.
        assert not organization_worker.process_due_round()
        clock[0] += timedelta(seconds=1)
        assert organization_worker.process_due_round()
        assert not organization_worker.process_due_round()
        for _ in range(100):
            assert organization_worker.process_email()
        assert not organization_worker.process_email()
        delivered = messages[index * 100:(index + 1) * 100]
        assert len({message["to"] for message in delivered}) == 100
        assert all(f"Round {index + 1}" in message["subject"] for message in delivered)
        target = next(message for message in delivered if message["to"] == target_email)
        first_tokens.append(invitation_token(target, "/round-invite"))
    assert len(set(first_tokens)) == 4

    token = first_tokens[-1]
    assert request("POST", "/student/rounds/preview", None, json={"token": first_tokens[0]}).status_code == 404
    preview = request("POST", "/student/rounds/preview", None, json={"token": token})
    assert preview.status_code == 200 and target_email not in preview.text
    assert request("POST", "/student/invitations/open", "other_student_a", json={"token": token}).status_code == 404
    assert request("POST", "/student/rounds/verify", None, json={"token": token}).status_code == 202
    assert request("POST", "/student/rounds/verify", None, json={"token": token}).status_code == 202
    assert organization_worker.process_onboarding_email()
    assert not organization_worker.process_onboarding_email()
    verification = invitation_token(messages[-1], "/accept-invitation")
    assert "Verify email</a>" in messages[-1]["html"]
    assert verification != token
    assert request("POST", "/auth/invitations/accept", None, json={"token": token}).status_code == 404
    response = request("POST", "/auth/invitations/accept", None, json={"token": verification})
    assert response.status_code == 200, response.text
    assert response.json()["interview_token"] == token
    ids["invited"] = uuid.UUID(response.json()["user"]["id"])
    assert request("POST", "/auth/invitations/accept", None, json={"token": verification}).status_code == 404
    with Session(engine) as db:
        assert db.get(OrganizationStudent, student_id).user_id == ids["invited"]
        assert db.scalar(select(func.count()).select_from(Invitation).where(Invitation.occurrence_id.is_not(None))) == 400
        assert db.scalar(select(func.count()).select_from(OrganizationInvitation).where(
            OrganizationInvitation.round_invitation_id.is_not(None),
        )) == 1
    versions = request("GET", f"/student/organizations/{organization_id}/resume-versions", "invited").json()
    assert any(version["id"] == resume_id for version in versions)
    preflight = request("POST", "/student/invitations/open", "invited", json={"token": token})
    assert preflight.status_code == 200 and preflight.json()["round"]["number"] == 4
    start = {"token": token, "resume_version_id": resume_id, "request_id": str(uuid.uuid4()), "consent": True}
    assert request("POST", "/student/invitations/start", "invited", json=start).status_code == 409
    clock[0] += timedelta(hours=1)
    attempt = request("POST", "/student/invitations/start", "invited", json=start)
    assert attempt.status_code == 200, attempt.text
    assert request("POST", "/student/invitations/start", "invited", json=start).json() == attempt.json()
    with Session(engine) as db:
        session_id = uuid.UUID(attempt.json()["session_id"])
        assert db.scalar(select(AttemptBilling).where(AttemptBilling.session_id == session_id)).lot_id is not None
        assert db.scalar(select(CampaignAttempt).where(CampaignAttempt.session_id == session_id)).campaign_settings["max_attempts"] == 1
    clock[0] = datetime.fromisoformat(rounds[-1]["closes_at"])
    assert organization_worker.process_due_round()
    assert not organization_worker.process_due_round()
    billing = request("GET", f"/organizations/{organization_id}/billing", "owner_a").json()
    assert (billing["credits_available"], billing["credits_held_for_rounds"], billing["credits_held_for_attempts"],
            billing["credits_consumed"]) == (399, 0, 1, 0)
    clock[0] = first_release
    assert request("POST", "/student/invitations/open", "student_a", json={"token": legacy}).status_code == 200


def test_payg_cross_month_pause_edit_remind_resend_and_cancel(commerce, round_mail, monkeypatch):
    request, ids, organization_id, _, engine = commerce
    clock, messages = round_mail
    clock[0] = datetime(2027, 1, 29, tzinfo=timezone.utc)
    base, _ = make_campaign(request, ids, organization_id, engine)
    organization = uuid.UUID(organization_id)
    configure_policy(request, organization_id, mode="payg", monthly_limit_paise=250, hold_paise=100)
    roster = request("GET", f"/organizations/{organization_id}/program-planning", "owner_a").json()["students"]
    student = next(row for row in roster if row["email"] == "student_a@example.com")
    other = next(row for row in roster if row["email"] == "other_student_a@example.com")
    payload = future_payload(clock, [student["id"]], first_at="2027-01-31T18:20", fixed=True,
                             release_lead_minutes=60, reminder_lead_minutes=15,
                             overrides={"max_attempts": 1, "title": "Technical", "duration_minutes": 30})
    schedule = request("POST", base + "/schedules", "owner_a", json=payload)
    assert schedule.status_code == 201, schedule.text
    schedule_path = base + "/schedules/" + schedule.json()["id"]
    listed = request("GET", base + "/rounds", "owner_a").json()["rounds"]
    occurrence = listed[0]
    round_path = base + "/rounds/" + occurrence["id"]
    with Session(engine) as db:
        assert payg_committed(db, organization, "2027-01") == 100
        assert payg_committed(db, organization, "2027-02") == 100
    assert request("PATCH", schedule_path, "owner_a", json={"paused": True}).status_code == 200
    clock[0] = datetime.fromisoformat(occurrence["release_at"])
    assert not organization_worker.process_due_round()
    edit = {
        **payload, "starts_at": "2027-01-31T18:25", "participant_ids": [student["id"], other["id"]],
        "overrides": {"preparation": "Review Python project examples."},
    }
    updated = request("PUT", round_path, "owner_a", json=edit)
    assert updated.status_code == 200, updated.text
    occurrence = updated.json()
    assert occurrence["settings"]["title"] == "Technical"
    assert request("PUT", round_path, "owner_a", json=edit).status_code == 200
    with Session(engine) as db:
        assert payg_committed(db, organization, "2027-01") == 200
        assert payg_committed(db, organization, "2027-02") == 200
        assert db.scalar(select(func.count()).select_from(RoundCapacity)) == 4
    assert request("PATCH", schedule_path, "owner_a", json={"paused": False}).status_code == 200
    clock[0] = datetime.fromisoformat(occurrence["release_at"])
    assert organization_worker.process_due_round()
    assert request("PUT", round_path, "owner_a", json={**payload, "starts_at": payload["first_at"]}).status_code == 409
    assert organization_worker.process_email()  # Legacy invitation uses a separate outbox row.
    messages.clear()

    original_sender = organization_worker.send_resend

    def fail_one(message, *, idempotency_key):
        if message["to"] == other["email"]:
            messages.append(message)
            return "failed", None
        return original_sender(message, idempotency_key=idempotency_key)

    with monkeypatch.context() as scoped:
        scoped.setattr(organization_worker, "send_resend", fail_one)
        assert organization_worker.process_email() and organization_worker.process_email()
    listed = request("GET", base + "/rounds", "owner_a").json()["rounds"][0]
    assert listed["delivery_failure"] == "partial" and listed["delivery"] == {"sent": 1, "failed": 1}
    original = next(message for message in messages if message["to"] == other["email"])
    calendar = base64.b64decode(original["attachments"][0]["content"]).decode()
    assert "DTSTART:20270131T182500Z" in calendar and "DTEND:20270131T185500Z" in calendar
    assert "Review Python project examples." in original["text"]
    assert "Review Python project examples." in original["html"]
    assert f'/round-invite#{invitation_token(original, "/round-invite")}"' in original["html"]
    assert request("POST", round_path + "/delivery", "owner_a", json={"operation": "resend"}).json() == {"queued": 1}
    assert request("POST", round_path + "/delivery", "owner_a", json={"operation": "resend"}).json() == {"queued": 0}
    assert organization_worker.process_email()
    assert invitation_token(messages[-1], "/round-invite") == invitation_token(original, "/round-invite")
    clock[0] = datetime.fromisoformat(occurrence["reminder_at"])
    assert organization_worker.process_due_round()
    assert organization_worker.process_email() and organization_worker.process_email()
    assert all("<h1" in message["html"] and ">Interview reminder</h1>" in message["html"] for message in messages[-2:])
    assert not organization_worker.process_due_round()
    revoked = next(item for item in listed["invitations"] if item["student_record_id"] == other["id"])
    operation = {"operation": "revoke", "invitation_id": revoked["id"]}
    assert request("POST", round_path + "/delivery", "owner_a", json=operation).status_code == 200
    assert request("POST", round_path + "/delivery", "owner_a", json=operation).status_code == 200
    assert request("POST", "/student/rounds/preview", None, json={
        "token": invitation_token(original, "/round-invite"),
    }).status_code == 404
    with Session(engine) as db:
        assert payg_committed(db, organization, "2027-01") == 100
        assert payg_committed(db, organization, "2027-02") == 100
    assert request("POST", round_path + "/delivery", "owner_a", json={"operation": "cancel"}).status_code == 200
    assert request("POST", round_path + "/delivery", "owner_a", json={"operation": "cancel"}).status_code == 200
    with Session(engine) as db:
        assert payg_committed(db, organization, "2027-01") == 0
        assert payg_committed(db, organization, "2027-02") == 0


def test_monthly_calendar_and_dst_validation(commerce, round_mail):
    request, ids, organization, _, engine = commerce
    clock, _ = round_mail
    base, _ = make_campaign(request, ids, organization, engine)
    configure_policy(request, organization, mode="payg", monthly_limit_paise=500, hold_paise=100)
    roster = request("GET", f"/organizations/{organization}/program-planning", "owner_a").json()["students"]
    clock[0] = datetime(2027, 1, 15, tzinfo=timezone.utc)
    payload = future_payload(clock, [roster[0]["id"]], cadence="monthly", round_count=3, first_at="2027-01-31T10:00")
    result = request("POST", base + "/schedules/preview", "owner_a", json=payload)
    assert result.status_code == 200, result.text
    assert [item["opens_at"][:10] for item in result.json()["rounds"]] == ["2027-01-31", "2027-02-28", "2027-03-31"]
    invalid = request("POST", base + "/schedules/preview", "owner_a", json={
        **payload, "cadence": "custom", "timezone": "America/New_York", "custom_dates": ["2027-03-14T02:30"],
    })
    assert invalid.status_code == 422 and "daylight-saving" in invalid.json()["detail"]
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(ProgramOccurrence)) == 0
        assert db.scalar(select(func.count()).select_from(RoundCapacity)) == 0
