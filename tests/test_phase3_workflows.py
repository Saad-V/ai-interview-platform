import base64
import hashlib
import hmac
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import fitz
import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.core.enums import InterviewStatus
from app.models.campaign import CampaignAttempt, Invitation, ResumeVersion
from app.models.commerce import AttemptBilling, CreditEntry, Invoice, ProviderUsage
from app.models.integrations import EmailDelivery, GoogleConnection
from app.models.interview_session import InterviewSession
from app.models.organization import OrganizationInvitation, OrganizationMembership, OrganizationStudent
from app.models.report import Report
from app.models.user import User
from app.services.billing import now_utc, reconcile_organization
from app.services.integration_secrets import decrypt, encrypt
from app.services.google_imports import SCOPES
from app.services.usage_meter import UsageScope, record_metered_usage, record_provider_usage, track_usage
from app.workers import organization_worker
from test_organization_workspaces import workspace_engine, workspaces  # noqa: F401


def test_sarvam_usage_costs_follow_model_and_unit(commerce, monkeypatch):
    request, _, org, _, engine = commerce

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 13, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr("app.services.usage_meter.datetime", FrozenDateTime)
    monkeypatch.setattr(settings, "sarvam_speech_pricing_plan", "payg")
    # A custom speech rate exceeds the previous 32-bit limit and takes precedence.
    response = request("POST", "/platform/billing/provider-rates", "platform", json={
        "model": "bulbul:v3", "unit": "tts_characters", "price_microrupees": 2_850_000_000,
        "effective_at": "2026-12-01T00:00:00Z",
    })
    assert response.status_code == 201, response.text
    with track_usage(UsageScope(organization_id=uuid.UUID(org))):
        record_metered_usage("sarvam-105b-conversations", {
            "input_tokens": 1000, "cached_input_tokens": 1000, "output_tokens": 1000, "reasoning_tokens": 50,
        }, "response", "text")
        record_metered_usage("saaras:v4", {"stt_seconds": 60}, "response", "stt")
        record_metered_usage("bulbul:v4-flash", {"tts_characters": 1000}, "response", "flash")
        record_metered_usage("bulbul:v3", {"tts_characters": 1000}, "response", "v3")
        record_metered_usage("saaras:v4", {"stt_seconds": 60}, "timeout", "unconfirmed", confirmed=False)
    with Session(engine) as db:
        receipts = {row.provider_request_id: row for row in db.scalars(select(ProviderUsage))}
        assert receipts["text"].cost_nanorupees == 35_250_000
        assert receipts["stt"].cost_nanorupees == 490_000_000
        assert receipts["flash"].cost_nanorupees == 2_000_000_000
        assert receipts["v3"].cost_nanorupees == 2_850_000_000
        assert receipts["unconfirmed"].cost_nanorupees is None
        assert receipts["v3"].rate_snapshot["tts_characters"]["id"] == response.json()["id"]
    # Receipt timestamps come from the database, so use the current report month.
    summary = request("GET", f"/platform/billing/organizations/{org}/summary", "platform").json()
    assert summary["provider_cost_by_model"]["saaras:v4"] == {"cost_nanorupees": 490_000_000, "unpriced_requests": 1}


@pytest.fixture
def commerce(workspaces, monkeypatch):
    request, ids, a, b, engine = workspaces
    monkeypatch.setattr(settings, "integration_encryption_key", Fernet.generate_key().decode())
    monkeypatch.setattr(settings, "razorpay_webhook_secret", "fixture-whsec")
    monkeypatch.setattr(settings, "razorpay_key_id", "rzp_test_fixture")
    monkeypatch.setattr("app.db.session.session_local", sessionmaker(engine))
    monkeypatch.setattr(organization_worker, "session_local", sessionmaker(engine))

    class Gateway:
        def create_order(self, checkout):
            return {
                "id": f"order_{checkout.id.hex}", "currency": "INR",
                "amount": checkout.amount_paise, "receipt": str(checkout.id),
            }

    monkeypatch.setattr("app.api.v1.billing.RazorpayGateway", Gateway)
    return request, ids, a, b, engine


def signed_event(request, name, entity, *, event_id=None, valid=True):
    key = "refund" if name.startswith("refund.") else "payment"
    raw = json.dumps({"event": name, "payload": {key: {"entity": entity}}}).encode()
    signature = hmac.new(b"fixture-whsec", raw, hashlib.sha256).hexdigest()
    return request(
        "POST", "/webhooks/razorpay", "student_a", content=raw,
        headers={
            "X-Razorpay-Signature": signature if valid else "incorrect",
            "X-Razorpay-Event-Id": event_id or f"event_{uuid.uuid4()}",
            "Content-Type": "application/json",
        },
    )


RESEND_TEST_SECRET = b"fixture-resend-signing-secret"


def resend_event(request, event, message_id, *, tags=None, stale=False, tampered=False):
    data = {"email_id": message_id}
    if tags:
        data["tags"] = {tag["name"]: tag["value"] for tag in tags}
    body = json.dumps({"type": event, "data": data}).encode()
    event_id = f"msg_{uuid.uuid4().hex}"
    timestamp = str(int(now_utc().timestamp()) - (360 if stale else 0))
    signature = base64.b64encode(hmac.digest(
        RESEND_TEST_SECRET, f"{event_id}.{timestamp}.".encode() + body, "sha256",
    )).decode()
    return request("POST", "/webhooks/resend", None, content=body + (b" " if tampered else b""), headers={
        "svix-id": event_id, "svix-timestamp": timestamp, "svix-signature": f"v1,{signature}",
        "Content-Type": "application/json",
    })


def set_resend_signing_secret(monkeypatch):
    monkeypatch.setattr(settings, "resend_webhook_secret", "whsec_" + base64.b64encode(RESEND_TEST_SECRET).decode())


def configure_policy(request, organization_id, **fields):
    response = request("PUT", f"/platform/billing/organizations/{organization_id}/policy", "platform", json=fields)
    assert response.status_code == 200, response.text


def upload_version(request, organization_id, name, filename, content):
    response = request(
        "POST", f"/student/organizations/{organization_id}/resume-versions", name,
        files={"file": (filename, content, "text/plain")},
    )
    assert response.status_code == 201, response.text
    return response.json()


def make_campaign(request, ids, a, engine, *, student="student_a"):
    response = request(
        "POST", f"/organizations/{a}/campaigns", "owner_a",
        files={"file": ("job.txt", b"Entry level Python developer. SQL desirable.", "text/plain")},
        data={
            "name": "Placement round", "role": "Python developer", "required_skills": "Python",
            "preferred_skills": "SQL", "duration_minutes": 10, "max_attempts": 2,
        },
    )
    assert response.status_code == 201, response.text
    campaign = response.json()["id"]
    base = f"/organizations/{a}/campaigns/{campaign}"
    assert request("PATCH", base, "owner_a", json={"status": "active"}).status_code == 200
    created = request("POST", base + "/invitations", "owner_a", json={"student_ids": [str(ids[student])]})
    assert created.status_code == 201, created.text
    with Session(engine) as db:
        row = db.scalar(select(EmailDelivery).join(Invitation, Invitation.id == EmailDelivery.invitation_id).where(
            Invitation.campaign_id == uuid.UUID(campaign),
        ))
        token = decrypt(row.encrypted_token)
    return base, token


def test_campaign_detail_and_grouped_participant_data_stay_in_the_organization(commerce):
    request, ids, a, b, engine = commerce
    base, _ = make_campaign(request, ids, a, engine)
    with Session(engine) as db:
        membership = db.scalar(select(OrganizationMembership).where(
            OrganizationMembership.organization_id == uuid.UUID(a),
            OrganizationMembership.user_id == ids["student_a"],
        ))
        membership.display_name = "Anika Rao"
        membership.student_number = "CS001"
        membership.department = "Computer Science"
        membership.semester = 3
        membership.year_of_study = 2
        db.commit()

    assert request("GET", base, "viewer").json()["name"] == "Placement round"
    assert request("GET", base.replace(a, b, 1), "owner_b").status_code == 404
    roster_url = f"/organizations/{a}/campaign-students"
    student = {
        "id": str(ids["student_a"]), "name": "Anika Rao", "number": "CS001", "email": "student_a@example.com",
        "branch": "Computer Science", "semester": 3, "year": 2,
    }
    response = request("GET", roster_url, "interviewer")
    assert response.status_code == 200, response.text
    assert student in response.json()
    assert {person["id"] for person in response.json()} == {str(ids[name]) for name in ("student_a", "other_student_a")}
    assert request("GET", roster_url, "viewer").status_code == 403
    assert request("GET", roster_url, "owner_b").status_code == 404

    invitation_url = base + "/invitations"
    response = request("POST", invitation_url, "owner_a", json={
        "student_ids": [str(ids["student_a"]), str(ids["other_student_a"])],
    })
    assert response.status_code == 201, response.text
    assert response.json() == {"queued": 1, "already_exists": 1}

    with Session(engine) as db:
        membership = db.scalar(select(OrganizationMembership).where(
            OrganizationMembership.organization_id == uuid.UUID(a),
            OrganizationMembership.user_id == ids["student_a"],
        ))
        membership.active = False
        db.commit()
    assert [person["id"] for person in request("GET", roster_url, "owner_a").json()] == [str(ids["other_student_a"])]
    roster = {row["student_id"]: row for row in request("GET", invitation_url, "owner_a").json()}
    assert roster[student["id"]]["student"] == student
    assert roster[student["id"]]["enrolled"] is False
    assert roster[str(ids["other_student_a"])]["enrolled"] is True


def test_email_onboarding_links_staff_and_unregistered_student_without_account_ids(commerce, monkeypatch):
    request, ids, a, b, engine = commerce
    team = f"/organizations/{a}/team"
    signup = "/auth/invitations"
    target = "placement@example.com"

    def token_for(email):
        with Session(engine) as db:
            invitation = db.scalar(select(OrganizationInvitation).where(
                OrganizationInvitation.email == email, OrganizationInvitation.revoked_at.is_(None),
            ))
            return decrypt(invitation.encrypted_token)

    assert request("POST", team + "/invitations", "administrator", json={
        "email": target, "role": "administrator",
    }).status_code == 403
    response = request("POST", team + "/invitations", "owner_a", json={"email": target, "role": "coordinator"})
    assert response.status_code == 201, response.text
    invite_id = response.json()["id"]
    assert request("POST", f"/organizations/{b}/team/invitations/{invite_id}/revoke", "owner_b").status_code == 404
    original = token_for(target)
    with Session(engine) as db:
        db.get(OrganizationInvitation, uuid.UUID(invite_id)).expires_at = now_utc() - timedelta(seconds=1)
        db.commit()
    assert request("POST", signup + "/preview", None, json={"token": original}).status_code == 404
    assert request("POST", team + f"/invitations/{invite_id}/resend", "owner_a").status_code == 200
    staff_token = token_for(target)
    assert staff_token != original
    assert request("POST", signup + "/accept", "owner_b", json={"token": staff_token}).status_code == 403

    monkeypatch.setattr(settings, "resend_api_key", "fixture-email")
    monkeypatch.setattr(settings, "resend_from_email", "invitations@example.com")
    monkeypatch.setattr(settings, "public_app_url", "https://aiin.example.com")
    set_resend_signing_secret(monkeypatch)
    sends = []

    def send(_url, **options):
        sends.append(options["json"])
        message_id = f"onboarding-{len(sends)}"
        if len(sends) == 1:
            tag, = sends[0]["tags"]
            stale_tag = {**tag, "value": tag["value"].split("-")[0] + "-old_generation"}
            assert resend_event(request, "email.bounced", "old-mail", tags=[stale_tag]).json() == {"status": "ignored"}
            assert resend_event(request, "email.delivered", message_id, tags=[tag]).json() == {"status": "received"}
        return httpx.Response(200, json={"id": message_id})

    monkeypatch.setattr(organization_worker.httpx, "post", send)
    assert organization_worker.process_onboarding_email() and not organization_worker.process_onboarding_email()
    assert sends[0]["to"] == target
    assert f"https://aiin.example.com/accept-invitation#{staff_token}" in sends[0]["text"]
    assert "Accept team invitation</a>" in sends[0]["html"]
    with Session(engine) as db:
        assert db.get(OrganizationInvitation, uuid.UUID(invite_id)).status == "delivered"
    assert request("POST", signup + "/accept", None, json={"token": staff_token, "password": "staff-fixture-password"}).status_code == 200
    assert request("POST", signup + "/accept", None, json={"token": staff_token, "password": "staff-fixture-password"}).status_code == 404
    assert request("GET", team, "owner_a").json()["invitations"][0]["state"] == "accepted"

    response = request("POST", team + "/invitations", "owner_a", json={"email": "owner_b@example.com", "role": "viewer"})
    assert response.status_code == 409, response.text
    assert [org["id"] for org in request("GET", "/workspaces", "owner_b").json()["organizations"]] == [b]

    revoked = request("POST", team + "/invitations", "owner_a", json={"email": "revoked@example.com", "role": "viewer"}).json()
    revoked_token = token_for("revoked@example.com")
    assert request("POST", team + f"/invitations/{revoked['id']}/revoke", "owner_a").status_code == 200
    assert request("POST", signup + "/accept", None, json={"token": revoked_token, "password": "never-accepted"}).status_code == 404

    email = "unregistered@example.com"
    roster = f"/organizations/{a}/students"
    record = request("POST", roster, "owner_a", json={
        "email": email, "display_name": "Unregistered Student", "student_number": "CS201", "department": "Computing",
        "semester": 3, "graduation_year": 2028,
    })
    assert record.status_code == 201, record.text
    student = record.json()
    assert student["user_id"] is None
    assert request("GET", roster, "coordinator", params={"q": email}).json()["items"] == [student]
    assert request("GET", f"/organizations/{b}/students/{student['id']}", "owner_b").status_code == 404
    with Session(engine) as db:
        assert db.scalar(select(User.id).where(User.email == email)) is None

    base, _ = make_campaign(request, ids, a, engine)
    result = request("POST", base + "/invitations", "owner_a", json={"student_ids": [student["id"]]})
    assert result.json() == {"queued": 1, "already_exists": 0}
    interview_token = token_for(email)
    assert organization_worker.process_onboarding_email()
    assert sends[-1]["to"] == email
    assert "Open interview invitation</a>" in sends[-1]["html"]
    assert f'href="https://aiin.example.com/accept-invitation#{interview_token}"' in sends[-1]["html"]
    result = request("POST", signup + "/accept", None, json={"token": interview_token, "password": "student-fixture-password"})
    assert result.status_code == 200, result.text
    assert result.json()["destination"] == "/invite"
    owner_email = "new-registration@example.com"
    registration = request("POST", "/auth/register/organization", None, json={
        "email": owner_email, "organization_name": "Example Campus", "organization_kind": "academic",
    })
    assert registration.status_code == 202, registration.text
    registration_token = token_for(owner_email)
    assert organization_worker.process_onboarding_email()
    assert sends[-1]["to"] == owner_email
    assert "Verify organization email</a>" in sends[-1]["html"]
    assert f'href="https://aiin.example.com/accept-invitation#{registration_token}"' in sends[-1]["html"]
    ids["new_candidate"] = uuid.UUID(result.json()["user"]["id"])
    accepted = request("POST", "/student/invitations/open", "new_candidate", json={"token": interview_token})
    assert accepted.status_code == 200 and accepted.json()["organization_id"] == a
    assert request("POST", "/student/invitations/open", "student_a", json={"token": interview_token}).status_code == 404
    with Session(engine) as db:
        assert db.get(OrganizationStudent, uuid.UUID(student["id"])).user_id == ids["new_candidate"]


def test_organization_staff_account_cannot_join_a_second_workspace(commerce):
    request, ids, a, b, engine = commerce
    response = request("POST", "/platform/organizations", "platform", json={
        "name": "Second workspace", "slug": "second-workspace", "kind": "academic",
        "owner_user_id": str(ids["owner_a"]),
    })
    assert response.status_code == 409, response.text
    direct = request("POST", f"/organizations/{b}/members", "owner_b", json={
        "user_id": str(ids["owner_a"]), "role": "viewer",
    })
    assert direct.status_code == 409, direct.text

    email = "invited-by-two@example.com"
    tokens = []
    for organization, owner in ((a, "owner_a"), (b, "owner_b")):
        invitation = request("POST", f"/organizations/{organization}/team/invitations", owner, json={
            "email": email, "role": "coordinator",
        })
        assert invitation.status_code == 201, invitation.text
        with Session(engine) as db:
            tokens.append(decrypt(db.get(OrganizationInvitation, uuid.UUID(invitation.json()["id"])).encrypted_token))
    accepted = request("POST", "/auth/invitations/accept", None, json={
        "token": tokens[0], "password": "staff-fixture-password",
    })
    assert accepted.status_code == 200, accepted.text
    ids["invited_staff"] = uuid.UUID(accepted.json()["user"]["id"])
    competing = request("POST", "/auth/invitations/accept", "invited_staff", json={"token": tokens[1]})
    assert competing.status_code == 409, competing.text
    assert [item["id"] for item in request("GET", "/workspaces", "invited_staff").json()["organizations"]] == [a]
    assert {item["id"] for item in request("GET", "/workspaces", "student_a").json()["organizations"]} == {a, b}


def test_paid_credits_invites_versions_and_refund(commerce, monkeypatch):
    request, ids, a, b, engine = commerce
    configure_policy(request, a, mode="credits")
    offer = request("POST", "/platform/billing/offers", "platform", json={
        "name": "Monthly", "months": 1, "credits": 2, "price_paise": 10000,
    }).json()
    checkout_payload = {"offer_id": offer["id"], "request_id": str(uuid.uuid4())}
    url = f"/organizations/{a}/billing/checkouts"
    checkout = request("POST", url, "owner_a", json=checkout_payload).json()
    assert request("POST", url, "owner_a", json=checkout_payload).json()["id"] == checkout["id"]
    assert request("POST", url, "viewer", json=checkout_payload).status_code == 403
    payment = {
        "id": "pay_fixture", "order_id": checkout["provider_order_id"], "amount": 10000,
        "currency": "INR", "status": "captured",
    }
    assert signed_event(request, "payment.captured", payment, valid=False).status_code == 401
    assert signed_event(request, "payment.captured", {**payment, "amount": 9999}).status_code == 409
    assert signed_event(request, "payment.captured", payment, event_id="event_fixture").status_code == 200
    assert signed_event(request, "payment.captured", payment, event_id="event_fixture").status_code == 200
    assert signed_event(request, "payment.captured", payment).status_code == 200
    assert request("GET", f"/organizations/{a}/billing", "owner_a").json()["credits_available"] == 2

    original = upload_version(request, a, "student_a", "first.txt", b"Python and SQL development experience.")
    duplicate = upload_version(request, a, "student_a", "renamed.txt", b"Python and SQL development experience.")
    alternate = upload_version(request, a, "student_a", "alternate.txt", b"Python practice project.")
    foreign = upload_version(request, b, "student_a", "other.txt", b"Other institutional context.")
    assert original["id"] == duplicate["id"] and original["id"] != alternate["id"]
    assert request("PUT", f"/student/organizations/{a}/resume-versions/{alternate['id']}/preferred", "student_a").json()["preferred"]
    assert request("GET", f"/student/organizations/{a}/resume-versions/{original['id']}/download", "student_a").content == b"Python and SQL development experience."

    base, token = make_campaign(request, ids, a, engine)
    assert request("POST", "/student/invitations/open", "student_b", json={"token": token}).status_code == 404
    assert request("POST", "/student/invitations/open", "student_a", json={"token": token}).status_code == 200
    billing = request("GET", f"/organizations/{a}/billing", "owner_a").json()
    assert (billing["credits_available"], billing["credits_consumed"], billing["credits_held_for_attempts"]) == (2, 0, 0)
    assert request("GET", base + "/invitations", "owner_b").status_code == 404
    starter = {"token": token, "resume_version_id": foreign["id"], "request_id": str(uuid.uuid4()), "consent": True}
    assert request("POST", "/student/invitations/start", "student_a", json=starter).status_code == 404
    starter["resume_version_id"] = original["id"]
    started = request("POST", "/student/invitations/start", "student_a", json=starter)
    assert started.status_code == 200, started.text
    assert request("POST", "/student/invitations/start", "student_a", json=starter).json() == started.json()
    assert request("POST", "/student/invitations/start", "student_a", json={**starter, "request_id": str(uuid.uuid4())}).status_code == 409
    invitation = request("GET", base + "/invitations", "owner_a").json()[0]
    assert invitation["attempts"][0]["match"]["score_percent"] == 100
    assert request("GET", f"/organizations/{a}/billing", "owner_a").json()["credits_available"] == 1

    session_id = uuid.UUID(started.json()["session_id"])
    with Session(engine) as db:
        assert db.scalar(select(CampaignAttempt.resume_version_id)) == uuid.UUID(original["id"])
        db.get(InterviewSession, session_id).status = InterviewStatus.COMPLETED
        db.commit()
        reconcile_organization(db, uuid.UUID(a))
        db.commit()
        reconcile_organization(db, uuid.UUID(a))
        db.commit()
        assert [entry.kind for entry in db.scalars(select(CreditEntry))].count("settle") == 1

    summary_path = f"/platform/billing/organizations/{a}/summary"
    summary = request("GET", summary_path, "platform").json()
    assert summary["subscription_allocated_paise"] == 5000
    assert summary["estimated_margin_nanorupees"] is None
    overhead_path = summary_path + f"/{summary['period']}/overhead"
    assert request("PUT", overhead_path, "owner_a", json={"overhead_paise": 100}).status_code == 403
    assert request("PUT", overhead_path, "platform", json={"overhead_paise": 100}).status_code == 200
    incomplete = request("GET", summary_path, "platform").json()
    assert incomplete["attempts_without_receipts"] == 1 and incomplete["estimated_margin_nanorupees"] is None
    with Session(engine) as db:
        db.add(ProviderUsage(
            organization_id=uuid.UUID(a), session_id=session_id, provider="sarvam", model="fixture",
            operation="evaluation", outcome="response", quantities={"input_tokens": 1500},
            rate_snapshot={}, cost_nanorupees=1_000_000_000,
        ))
        db.commit()
    assert request("GET", summary_path, "platform").json()["estimated_margin_nanorupees"] == 48_000_000_000

    assert request("POST", base + f"/invitations/{invitation['id']}", "owner_a", json={"operation": "reminder"}).status_code == 200
    assert request("POST", "/student/invitations/open", "student_a", json={"token": token}).status_code == 404
    refund = {"id": "refund_fixture", "payment_id": payment["id"], "amount": 10000, "currency": "INR", "status": "processed"}
    class RefundedOrder:
        def payments(self, checkout):
            return [{**payment, "status": "refunded", "amount_refunded": 10000}]

        def refunds(self, payment_id):
            assert payment_id == payment["id"]
            return [refund]

    monkeypatch.setattr("app.api.v1.billing.RazorpayGateway", RefundedOrder)
    reconciliation = f"/platform/billing/checkouts/{checkout['id']}/reconcile"
    assert request("POST", reconciliation, "owner_a").status_code == 403
    assert request("POST", reconciliation, "platform").json()["status"] == "refunded"
    assert request("POST", reconciliation, "platform").json()["refunded_paise"] == 10000
    assert signed_event(request, "refund.processed", refund).status_code == 200
    assert signed_event(request, "refund.processed", refund).status_code == 200
    assert request("GET", f"/organizations/{a}/billing", "owner_a").json()["credits_available"] == 0


def test_payg_usage_limit_and_invoice_exports(commerce, monkeypatch, tmp_path):
    request, ids, a, b, engine = commerce
    configure_policy(request, a, mode="payg", monthly_limit_paise=1000, hold_paise=600, markup_bps=2500, fee_paise=5)
    _, token = make_campaign(request, ids, a, engine)
    resume = upload_version(request, a, "student_a", "candidate.txt", b"I built Python inventory systems.")
    started = request("POST", "/student/invitations/start", "student_a", json={
        "token": token, "resume_version_id": resume["id"], "request_id": str(uuid.uuid4()), "consent": True,
    })
    assert started.status_code == 200, started.text
    session_id = uuid.UUID(started.json()["session_id"])
    _, token_two = make_campaign(request, ids, a, engine, student="other_student_a")
    other = upload_version(request, a, "other_student_a", "other.txt", b"I used Python for analysis.")
    assert request("POST", "/student/invitations/start", "other_student_a", json={
        "token": token_two, "resume_version_id": other["id"], "request_id": str(uuid.uuid4()), "consent": True,
    }).status_code == 402

    for unit in ["input_tokens", "output_tokens", "cached_input_tokens"]:
        response = request("POST", "/platform/billing/provider-rates", "platform", json={
            "model": "fixture", "unit": unit, "price_microrupees": 100_000_000,
            "effective_at": "2020-01-01T00:00:00Z",
        })
        assert response.status_code == 201, response.text
    with track_usage(UsageScope(organization_id=uuid.UUID(a), student_id=ids["student_a"], session_id=session_id, operation="preparation")):
        record_provider_usage("fixture", {
            "id": "receipt-1", "usage": {"prompt_tokens": 6000, "completion_tokens": 4000,
                                        "prompt_tokens_details": {"cached_tokens": 1000}},
        }, "response")
    with Session(engine) as db:
        receipt = db.scalar(select(ProviderUsage))
        assert receipt.cost_nanorupees == 1_000_000_000
        assert receipt.quantities["cached_input_tokens"] == 1000
        db.get(InterviewSession, session_id).status = InterviewStatus.COMPLETED
        db.add(Report(interview_session_id=session_id, overall_score=75, report_json={"report_status": "COMPLETED"}))
        db.commit()
        reconcile_organization(db, uuid.UUID(a))
        db.commit()
        billed = db.scalar(select(AttemptBilling).where(AttemptBilling.session_id == session_id))
        assert billed.charge_paise == 130
        period = billed.period
    monkeypatch.setattr("app.services.billing.current_period", lambda: "2099-12")
    close = request("POST", f"/platform/billing/organizations/{a}/invoices/{period}", "platform")
    assert close.status_code == 201, close.text
    invoice = close.json()
    assert invoice["amount_paise"] == 130
    assert request("POST", f"/platform/billing/organizations/{a}/invoices/{period}", "platform").json() == invoice
    with Session(engine) as db:
        snapshot = db.get(Invoice, uuid.UUID(invoice["id"])).snapshot
        assert snapshot["provider_units"] == {"input_tokens": 5000, "cached_input_tokens": 1000, "output_tokens": 4000}
        assert snapshot["billable_interviews"] == 1
    path = f"/organizations/{a}/billing/invoices/{invoice['id']}"
    assert request("GET", path + "/csv", "owner_b").status_code == 404
    assert "1.30" in request("GET", path + "/csv", "owner_a").text
    statement = request("GET", f"/organizations/{a}/billing/statement.csv?period={period}", "owner_a")
    assert statement.status_code == 200, statement.text
    assert "billable_interviews,1" in statement.text
    assert "input_tokens" not in statement.text
    provider_usage = f"/platform/billing/organizations/{a}/usage"
    assert request("GET", provider_usage, "owner_a", params={"period": period}).status_code == 403
    monthly_receipts = request("GET", provider_usage, "platform", params={"period": period})
    assert monthly_receipts.status_code == 200, monthly_receipts.text
    assert len(monthly_receipts.json()) == 1
    assert request("GET", provider_usage, "platform", params={"period": "2099-11"}).json() == []
    assert request("GET", provider_usage, "platform", params={"period": period, "unpriced_only": True}).json() == []
    with fitz.open(stream=request("GET", path + "/pdf", "owner_a").content, filetype="pdf") as invoice_pdf:
        assert "INR 1.30" in invoice_pdf[0].get_text()
        invoice_pdf[0].get_pixmap().save(tmp_path / "invoice.png")


def test_google_import_worker_exact_matching_and_repeat_deduplication(commerce, monkeypatch):
    request, ids, a, b, engine = commerce
    with Session(engine) as db:
        student = db.get(User, ids["student_a"])
        email = student.email
        db.add(GoogleConnection(organization_id=uuid.UUID(a), encrypted_refresh_token=encrypt("fixture-refresh")))
        db.commit()

    class Gateway:
        def __init__(self, access_token):
            assert access_token == "fixture-access"

        def fetch(self, job):
            return [("known", email, "0", "drive_id_demo_1"), ("unknown", "wrong@example.com", "", "drive_id_demo_2")], None

        def download(self, file_id):
            return "candidate.txt", b"Synthetic Python developer resume."

        def close(self):
            pass

    monkeypatch.setattr(organization_worker, "GoogleImportGateway", Gateway)
    monkeypatch.setattr(organization_worker, "token_request", lambda **_: {"access_token": "fixture-access"})
    path = f"/organizations/{a}/google/imports"
    for expected in ["imported", "duplicate"]:
        job = request("POST", path, "owner_a", json={
            "source_type": "forms", "source_id": "fixture_forms_id", "file_field": "file",
        })
        assert job.status_code == 202, job.text
        assert organization_worker.process_import()
        result = request("GET", path + "/" + job.json()["id"], "owner_a").json()
        assert result["status"] == "completed"
        assert {row["status"] for row in result["rows"]} == {expected, "review"}
    with Session(engine) as db:
        versions = db.scalars(select(ResumeVersion)).all()
        assert len(versions) == 1 and versions[0].source == "google"


def test_two_starts_cannot_reserve_the_same_payg_headroom(commerce):
    request, ids, a, _, engine = commerce
    configure_policy(request, a, mode="payg", monthly_limit_paise=100, hold_paise=100)
    candidates = []
    for name in ("student_a", "other_student_a"):
        _, token = make_campaign(request, ids, a, engine, student=name)
        resume = upload_version(request, a, name, "sample.txt", b"Python and SQL")
        candidates.append((name, {"token": token, "resume_version_id": resume["id"], "request_id": str(uuid.uuid4()), "consent": True}))

    def start(candidate):
        name, body = candidate
        return request("POST", "/student/invitations/start", name, json=body).status_code

    if engine.dialect.name == "postgresql":
        with ThreadPoolExecutor(max_workers=2) as executor:
            statuses = list(executor.map(start, candidates))
    else:
        statuses = [start(candidate) for candidate in candidates]
    assert sorted(statuses) == [200, 402]


def test_google_oauth_browser_binding_and_resend_tracking(commerce, monkeypatch):
    request, ids, a, _, engine = commerce
    monkeypatch.setattr(settings, "public_app_url", "http://localhost:5173")
    monkeypatch.setattr(settings, "google_client_id", "fixture-client")
    monkeypatch.setattr(settings, "google_client_secret", "fixture-secret")
    monkeypatch.setattr(settings, "google_redirect_uri", "http://localhost:5173/api/v1/integrations/google/callback")
    monkeypatch.setattr("app.api.v1.integrations.token_request", lambda **_: {
        "refresh_token": "fixture-refresh", "scope": " ".join(SCOPES),
    })
    response = request("POST", f"/organizations/{a}/google/authorize", "owner_a")
    assert response.status_code == 200, response.text
    query = parse_qs(urlsplit(response.json()["authorization_url"]).query)
    assert query["code_challenge_method"] == ["S256"]
    callback = f"/integrations/google/callback?state={query['state'][0]}&code=fixture-code"
    invalid = request("GET", callback, "owner_a", headers={"Cookie": "aiin_google_oauth=forged"}, follow_redirects=False)
    assert invalid.status_code == 400
    assert request("GET", callback, "owner_a", follow_redirects=False).status_code == 303
    assert request("GET", callback, "owner_a", follow_redirects=False).status_code == 400

    base, token = make_campaign(request, ids, a, engine)
    monkeypatch.setattr(settings, "resend_api_key", "fixture-token")
    monkeypatch.setattr(settings, "resend_from_email", "sender@example.com")
    set_resend_signing_secret(monkeypatch)
    sent = []

    def send(url, **kwargs):
        assert url == "https://api.resend.com/emails"
        assert kwargs["headers"]["Authorization"] == "Bearer fixture-token"
        assert kwargs["headers"]["Idempotency-Key"].startswith("aiin/invitation/")
        sent.append(kwargs["json"])
        return httpx.Response(200, json={"id": "message-fixture"})

    monkeypatch.setattr(organization_worker.httpx, "post", send)
    assert organization_worker.process_email()
    assert not organization_worker.process_email()
    assert len(sent) == 1 and f"/invite#{token}" in sent[0]["text"]
    assert f'/invite#{token}"' in sent[0]["html"]
    assert "Open interview invitation</a>" in sent[0]["html"]
    assert resend_event(request, "email.delivered", "message-fixture", tampered=True).status_code == 401
    assert resend_event(request, "email.delivered", "message-fixture", stale=True).status_code == 401
    for _ in range(2):
        assert resend_event(request, "email.delivered", "message-fixture").status_code == 200
    assert request("GET", base + "/invitations", "owner_a").json()[0]["delivery"] == "delivered"
    assert resend_event(request, "email.complained", "message-fixture", tags=sent[0]["tags"]).status_code == 200
    assert resend_event(request, "email.sent", "message-fixture", tags=sent[0]["tags"]).status_code == 200
    assert request("GET", base + "/invitations", "owner_a").json()[0]["delivery"] == "complained"
