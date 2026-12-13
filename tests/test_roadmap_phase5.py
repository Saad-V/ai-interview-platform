from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.commerce import Checkout, CreditEntry, Invoice
from app.models.integrations import StatementEmail
from app.models.interview_event import InterviewEvent
from app.models.interview_session import InterviewSession
from app.services.billing import current_period, now_utc, period_bounds
from app.services.retention import prune_operational_metadata
from app.workers import organization_worker

from test_organization_workspaces import seed_existing_session, workspace_engine, workspaces  # noqa: F401
from test_phase3_workflows import commerce, configure_policy, make_campaign, signed_event, upload_version  # noqa: F401


def test_platform_plan_can_be_saved_unpublished_and_released_to_organizations(commerce):
    request, _, organization, _, _ = commerce
    catalog = "/platform/billing/offers"
    billing = f"/organizations/{organization}/billing"
    fields = {"name": " Monthly placement ", "months": 1, "credits": 50, "price_paise": 25000, "active": False}
    assert request("POST", catalog, "owner_a", json=fields).status_code == 403
    assert request("POST", catalog, "platform", json={**fields, "name": "   "}).status_code == 422
    created = request("POST", catalog, "platform", json=fields)
    assert created.status_code == 201, created.text
    offer = created.json()
    assert offer["name"] == "Monthly placement" and offer["months"] == 1 and not offer["active"]
    assert request("GET", billing, "owner_a").json()["offers"] == []
    assert request("POST", f"{billing}/checkouts", "owner_a", json={
        "offer_id": offer["id"], "request_id": str(uuid4()),
    }).status_code == 404
    publish = request("PATCH", f"{catalog}/{offer['id']}?active=true", "platform")
    assert publish.status_code == 200 and publish.json()["active"]
    assert [row["id"] for row in request("GET", billing, "owner_a").json()["offers"]] == [offer["id"]]
    assert request("PATCH", f"{catalog}/{offer['id']}?active=false", "platform").status_code == 200
    assert request("GET", billing, "owner_a").json()["offers"] == []


def test_prepaid_renewal_starts_after_current_term_and_grants_once(commerce):
    request, _, organization, other, engine = commerce
    path = f"/organizations/{organization}/billing"
    offer = request("POST", "/platform/billing/offers", "platform", json={
        "name": "Monthly plan", "months": 1, "credits": 20, "price_paise": 20_000,
    }).json()

    def checkout(**selection):
        result = request("POST", f"{path}/checkouts", "owner_a", json={"request_id": str(uuid4()), **selection})
        assert result.status_code == 201, result.text
        return result.json()

    def capture(row, payment):
        return signed_event(request, "payment.captured", {
            "id": payment, "order_id": row["provider_order_id"], "amount": row["amount_paise"],
            "currency": "INR", "status": "captured",
        })

    def dashboard():
        return request("GET", path, "owner_a").json()

    initial = checkout(offer_id=offer["id"])
    assert dashboard()["subscriptions"][0]["status"] == "pending_payment"
    assert dashboard()["credits_available"] == 0
    assert capture(initial, "payment_initial").status_code == 200
    term = dashboard()["subscriptions"][0]
    assert term["status"] == "active"
    assert dashboard()["mode"] == "credits"
    assert dashboard()["credits_available"] == 20
    assert request("PATCH", f"/organizations/{other}/billing/subscriptions/{term['id']}", "owner_b", json={
        "cancel_at_term_end": True,
    }).status_code == 404
    assert request("PATCH", f"{path}/subscriptions/{term['id']}", "owner_a", json={
        "cancel_at_term_end": True,
    }).status_code == 200
    assert request("POST", f"{path}/checkouts", "owner_a", json={
        "request_id": str(uuid4()), "renewal_of_id": term["id"],
    }).status_code == 409
    assert request("PATCH", f"{path}/subscriptions/{term['id']}", "owner_a", json={
        "cancel_at_term_end": False,
    }).status_code == 200

    abandoned = checkout(renewal_of_id=term["id"])
    with Session(engine) as db, db.begin():
        db.get(Checkout, UUID(abandoned["id"])).created_at = now_utc() - timedelta(minutes=15)
    assert next(row for row in dashboard()["subscriptions"] if row["checkout_id"] == term["checkout_id"])["can_renew"]
    successor = checkout(renewal_of_id=term["id"])
    assert successor["id"] != abandoned["id"]
    assert checkout(renewal_of_id=term["id"])["id"] == successor["id"]
    assert capture(successor, "payment_renewed").status_code == 200
    assert capture(successor, "payment_renewed").status_code == 200
    assert capture(abandoned, "payment_late_renewal").status_code == 200
    scheduled = next(row for row in dashboard()["subscriptions"] if row["checkout_id"] == successor["id"])
    assert scheduled["status"] == "scheduled"
    assert scheduled["starts_at"] == term["expires_at"]
    assert scheduled["renewed_from_id"] == term["id"]
    assert next(row for row in dashboard()["subscriptions"] if row["checkout_id"] == abandoned["id"])["status"] == "payment_review"
    assert dashboard()["credits_available"] == 20
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(CreditEntry).where(CreditEntry.kind == "grant")) == 2

    refund = signed_event(request, "refund.processed", {
        "id": "refund_renewed", "payment_id": "payment_renewed", "amount": successor["amount_paise"],
        "currency": "INR", "status": "processed",
    })
    assert refund.status_code == 200, refund.text
    terms = {row["checkout_id"]: row for row in dashboard()["subscriptions"]}
    assert terms[successor["id"]]["status"] == "cancelled"
    assert terms[initial["id"]]["can_renew"]


def test_monthly_statement_outbox_and_internal_portfolio(commerce, monkeypatch):
    request, _, organization, _, engine = commerce
    period = current_period()
    monkeypatch.setattr(settings, "billing_statement_email_enabled", True)
    monkeypatch.setattr(settings, "operations_metrics_token", "metrics-test-token")
    monkeypatch.setattr("app.services.billing.current_period", lambda: "2099-12")
    configure_policy(request, organization, mode="credits")
    offer = request("POST", "/platform/billing/offers", "platform", json={
        "name": "Recharge", "months": 0, "credits": 8, "price_paise": 800,
    }).json()
    path = f"/organizations/{organization}/billing"
    checkout = request("POST", f"{path}/checkouts", "owner_a", json={
        "offer_id": offer["id"], "request_id": str(uuid4()),
    }).json()
    assert signed_event(request, "payment.captured", {
        "id": "payment_recharge", "order_id": checkout["provider_order_id"], "amount": 800,
        "currency": "INR", "status": "captured",
    }).status_code == 200

    organization_worker.reconcile_due_billing()
    organization_worker.reconcile_due_billing()
    with Session(engine) as db:
        invoice = db.scalar(select(Invoice))
        assert invoice.period == period
        assert invoice.snapshot["credits"]["recharge"] == {"purchased": 8, "refunded": 0, "available": 8}
        assert db.scalar(select(func.count()).select_from(StatementEmail)) == 1

    sent = []

    def send(message, *, idempotency_key):
        sent.append((message, idempotency_key))
        return "sent", "statement-test-id"

    monkeypatch.setattr(organization_worker, "email_origin", lambda: "https://example.com")
    monkeypatch.setattr(organization_worker, "send_resend", send)
    monkeypatch.setattr(organization_worker, "resend_ready_at", 0)
    assert organization_worker.process_statement_email()
    assert not organization_worker.process_statement_email()
    assert sent[0][0]["to"] == "owner_a@example.com"
    assert f"/organization/institution-a/billing?period={period}" in sent[0][0]["text"]
    assert "View usage statement</a>" in sent[0][0]["html"]
    assert sent[0][1].startswith("aiin/statement/")
    assert request("GET", f"{path}/statement.csv?period={period}", "owner_b").status_code == 404
    statement = request("GET", f"{path}/statement.csv?period={period}", "owner_a")
    assert statement.status_code == 200, statement.text
    assert "recharge,purchased,8" in statement.text
    assert "cost_nanorupees" not in statement.text
    assert request("GET", "/platform/billing/portfolio", "owner_a").status_code == 403
    portfolio = request("GET", "/platform/billing/portfolio", "platform")
    assert portfolio.status_code == 200, portfolio.text
    assert portfolio.json()["student_records"] >= 4
    assert request("GET", "/internal/metrics", None).status_code == 401
    metrics = request("GET", "/internal/metrics", None, headers={"Authorization": "Bearer metrics-test-token"})
    assert metrics.status_code == 200
    assert "aiin_unpaid_invoices 0" in metrics.text
    assert "owner_a@example.com" not in metrics.text


def test_payg_overdue_recovers_with_self_service_payment(commerce):
    request, ids, organization, _, engine = commerce
    configure_policy(request, organization, mode="payg", monthly_limit_paise=1000,
                     hold_paise=100, overdue_grace_days=0)
    prior_period = (period_bounds(current_period())[0] - timedelta(days=1)).date().strftime("%Y-%m")
    with Session(engine, expire_on_commit=False) as db:
        invoice = Invoice(organization_id=UUID(organization), period=prior_period, amount_paise=150, snapshot={})
        db.add(invoice)
        db.commit()
    _, token = make_campaign(request, ids, organization, engine)
    resume = upload_version(request, organization, "student_a", "candidate.txt", b"I built inventory systems.")
    fields = {"token": token, "resume_version_id": resume["id"], "request_id": str(uuid4()), "consent": True}
    assert request("POST", "/student/invitations/start", "student_a", json=fields).status_code == 402
    path = f"/organizations/{organization}/billing"
    checkout = request("POST", f"{path}/checkouts", "owner_a", json={
        "invoice_id": str(invoice.id), "request_id": str(uuid4()),
    }).json()
    payment = {"order_id": checkout["provider_order_id"], "amount": 150}
    assert signed_event(request, "payment.failed", {**payment, "status": "failed", "id": "failed_invoice"}).status_code == 200
    assert request("GET", path, "owner_a").json()["payg_payment_overdue"]
    assert signed_event(request, "payment.captured", {
        **payment, "status": "captured", "id": "paid_invoice", "currency": "INR",
    }).status_code == 200
    assert not request("GET", path, "owner_a").json()["payg_payment_overdue"]
    assert request("POST", "/student/invitations/start", "student_a", json=fields).status_code == 200


def test_abandoned_invoice_checkout_expires_and_duplicate_late_capture_can_be_refunded(commerce, monkeypatch):
    request, _, organization, _, engine = commerce
    with Session(engine, expire_on_commit=False) as db, db.begin():
        invoice = Invoice(organization_id=UUID(organization), period="2025-01", amount_paise=20000, snapshot={})
        db.add(invoice)
    path = f"/organizations/{organization}/billing"
    selection = {"invoice_id": str(invoice.id), "request_id": str(uuid4())}
    original = request("POST", f"{path}/checkouts", "owner_a", json=selection).json()
    assert original["status"] == "pending"
    with Session(engine) as db, db.begin():
        db.get(Checkout, UUID(original["id"])).created_at = now_utc() - timedelta(minutes=15)
    expired = request("POST", f"{path}/checkouts", "owner_a", json=selection).json()
    assert (expired["id"], expired["status"], expired["public_key"]) == (original["id"], "expired", None)

    monkeypatch.setattr(settings, "razorpay_key_secret", None)
    organization_worker.reconcile_due_payments()
    with Session(engine) as db:
        assert db.get(Checkout, UUID(original["id"])).status == "expired"

    replacement = request("POST", f"{path}/checkouts", "owner_a", json={**selection, "request_id": str(uuid4())}).json()
    assert replacement["id"] != original["id"] and replacement["status"] == "pending"
    for row, payment_id in ((replacement, "replacement_capture"), (original, "late_capture")):
        result = signed_event(request, "payment.captured", {
            "id": payment_id, "status": "captured", "order_id": row["provider_order_id"],
            "amount": 20000, "currency": "INR",
        })
        assert result.status_code == 200, result.text
    with Session(engine) as db:
        assert db.get(Invoice, invoice.id).paid_paise == 20000
        assert db.get(Checkout, UUID(original["id"])).status == "payment_review"
    refund = signed_event(request, "refund.processed", {
        "id": "late_capture_refund", "payment_id": "late_capture", "status": "processed", "amount": 20000, "currency": "INR",
    })
    assert refund.status_code == 200, refund.text
    with Session(engine) as db:
        assert db.get(Invoice, invoice.id).paid_paise == 20000
        assert db.get(Checkout, UUID(original["id"])).status == "refunded"


def test_worker_recovers_order_after_create_timeout(commerce, monkeypatch):
    request, _, organization, _, engine = commerce
    offer = request("POST", "/platform/billing/offers", "platform", json={
        "name": "Annual", "months": 12, "credits": 8, "price_paise": 800,
    }).json()
    path = f"/organizations/{organization}/billing"
    checkout = request("POST", f"{path}/checkouts", "owner_a", json={
        "offer_id": offer["id"], "request_id": str(uuid4()),
    }).json()
    with Session(engine) as db:
        db.execute(update(Checkout).where(Checkout.id == UUID(checkout["id"])).values(
            status="creating", provider_order_id=None, created_at=now_utc() - timedelta(minutes=5),
        ))
        db.commit()

    class Gateway:
        def find_order(self, row):
            return None

        def create_order(self, row):
            return {"id": "order_retry", "receipt": str(row.id), "amount": 800, "currency": "INR"}

        def payments(self, row):
            return [{"id": "recovered_payment", "order_id": "order_retry", "status": "captured",
                     "amount": 800, "currency": "INR"}]

    monkeypatch.setattr(settings, "razorpay_key_secret", "test-key")
    monkeypatch.setattr(organization_worker, "RazorpayGateway", Gateway)
    organization_worker.reconcile_due_payments()
    organization_worker.reconcile_due_payments()
    assert request("GET", path, "owner_a").json()["credits_available"] == 8


def test_operational_retention_preserves_interview_and_recent_events(workspaces, monkeypatch):
    _, ids, organization, _, engine = workspaces
    session_id = UUID(seed_existing_session(engine, ids["student_a"], organization))
    monkeypatch.setattr(settings, "operational_metadata_retention_days", 30)
    now = now_utc()
    with Session(engine) as db, db.begin():
        db.add_all([
            InterviewEvent(interview_session_id=session_id, kind="old", created_at=now - timedelta(days=31)),
            InterviewEvent(interview_session_id=session_id, kind="recent", created_at=now - timedelta(days=29)),
        ])
        db.flush()
        assert prune_operational_metadata(db)["events"] == 1
    with Session(engine) as db:
        assert db.get(InterviewSession, session_id)
        assert db.scalars(select(InterviewEvent.kind)).all() == ["recent"]
