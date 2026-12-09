import hashlib
import hmac
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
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
from app.models.report import Report
from app.models.user import User
from app.services.billing import reconcile_organization
from app.services.integration_secrets import decrypt, encrypt
from app.services.google_imports import SCOPES
from app.services.usage_meter import UsageScope, record_provider_usage, track_usage
from app.workers import organization_worker
from test_organization_workspaces import workspace_engine, workspaces  # noqa: F401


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


def test_google_oauth_browser_binding_and_postmark_tracking(commerce, monkeypatch):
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
    monkeypatch.setattr(settings, "postmark_server_token", "fixture-token")
    monkeypatch.setattr(settings, "postmark_from_email", "sender@example.com")
    monkeypatch.setattr(settings, "postmark_webhook_secret", "fixture-basic")
    sent = []

    def send(url, **kwargs):
        assert url == "https://api.postmarkapp.com/email"
        sent.append(kwargs["json"])
        return httpx.Response(200, json={"MessageID": "message-fixture"})

    monkeypatch.setattr(organization_worker.httpx, "post", send)
    assert organization_worker.process_email()
    assert not organization_worker.process_email()
    assert len(sent) == 1 and f"/invite#{token}" in sent[0]["TextBody"]
    payload = {"RecordType": "Delivery", "MessageID": "message-fixture"}
    assert request("POST", "/webhooks/postmark", "student_a", json=payload).status_code == 401
    import base64
    credentials = base64.b64encode(b"postmark:fixture-basic").decode()
    for _ in range(2):
        assert request("POST", "/webhooks/postmark", "student_a", json=payload, headers={
            "Authorization": f"Basic {credentials}",
        }).status_code == 200
    assert request("GET", base + "/invitations", "owner_a").json()[0]["delivery"] == "delivered"
