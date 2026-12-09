import csv
import io
import json
import uuid
from datetime import datetime
from typing import Literal

import fitz
from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import func, select

from app.api.v1.organizations import CurrentUser, Database, PlatformAdmin, commit, record_event, require_staff
from app.core.config import settings
from app.models.commerce import AttemptBilling, BillingOffer, BillingPolicy, Checkout, Invoice, PaymentEvent, ProviderRate, ProviderUsage
from app.models.organization import OrganizationRole
from app.services.billing import (
    build_invoice, credit_lots, current_period, now_utc, organization_lock, period_bounds, usage_for_period,
)
from app.services.payments import RazorpayGateway, apply_provider_payment, attach_provider_order, verify_webhook

router = APIRouter(tags=["Commercial billing"])
BILLING_PERIOD = r"^\d{4}-(0[1-9]|1[0-2])$"
BILLING_READERS = {OrganizationRole.OWNER, OrganizationRole.ADMINISTRATOR}


class OfferData(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    months: Literal[0, 1, 6, 12]
    credits: int = Field(ge=1, le=1_000_000)
    price_paise: int = Field(ge=100, le=1_000_000_000)
    validity_days: int = Field(default=365, ge=1, le=3650)


class PolicyData(BaseModel):
    mode: Literal["credits", "payg"]
    monthly_limit_paise: int = Field(default=0, ge=0, le=1_000_000_000)
    hold_paise: int = Field(default=0, ge=0, le=1_000_000_000)
    markup_bps: int = Field(default=0, ge=0, le=100_000)
    fee_paise: int = Field(default=0, ge=0, le=10_000_000)
    suspended: bool = False
    credit_order: Literal["subscription_first", "earliest_expiry"] = "subscription_first"


class RateData(BaseModel):
    provider: Literal["sarvam"] = "sarvam"
    model: str = Field(min_length=1, max_length=100)
    unit: Literal["input_tokens", "cached_input_tokens", "output_tokens", "stt_seconds", "tts_characters", "embedding_tokens", "document_pages"]
    price_microrupees: int = Field(ge=0, le=2_000_000_000)
    effective_at: AwareDatetime


class CheckoutData(BaseModel):
    request_id: uuid.UUID
    offer_id: uuid.UUID | None = None
    invoice_id: uuid.UUID | None = None


class ReconcileUsage(BaseModel):
    cost_nanorupees: int = Field(ge=0, le=1_000_000_000_000_000)


def expose(row, keys):
    return {key: getattr(row, key) for key in keys.split()}


def offer_view(row):
    return expose(row, "id name months credits price_paise validity_days active")


def checkout_view(row):
    result = expose(row, "id invoice_id amount_paise provider_order_id status refunded_paise created_at")
    result["public_key"] = settings.razorpay_key_id if row.provider_order_id else None
    return result


@router.post("/platform/billing/offers", status_code=201)
def create_offer(payload: OfferData, db: Database, admin: PlatformAdmin):
    offer = BillingOffer(**payload.model_dump())
    db.add(offer)
    commit(db, "Plan could not be saved.")
    return offer_view(offer)


@router.patch("/platform/billing/offers/{offer_id}")
def set_offer_active(offer_id: uuid.UUID, active: bool, db: Database, admin: PlatformAdmin):
    offer = db.get(BillingOffer, offer_id)
    if offer is None:
        raise HTTPException(404, "Billing offer not found.")
    offer.active = active
    commit(db, "Offer could not be updated.")
    return offer_view(offer)


@router.get("/platform/billing/offers")
def platform_offers(db: Database, admin: PlatformAdmin):
    return [offer_view(offer) for offer in db.scalars(select(BillingOffer).order_by(BillingOffer.created_at.desc()).limit(250))]


@router.put("/platform/billing/organizations/{organization_id}/policy")
def set_policy(organization_id: uuid.UUID, payload: PolicyData, db: Database, admin: PlatformAdmin):
    organization_lock(db, organization_id)
    if payload.mode == "payg" and not 0 < payload.hold_paise <= payload.monthly_limit_paise:
        raise HTTPException(422, "PAYG requires a positive reservation within the monthly spending limit.")
    if payload.mode == "payg" and payload.hold_paise < payload.fee_paise:
        raise HTTPException(422, "The reservation must cover the fixed fee.")
    policy = db.scalar(select(BillingPolicy).where(BillingPolicy.organization_id == organization_id))
    if policy is None:
        policy = BillingPolicy(id=uuid.uuid4(), organization_id=organization_id, **payload.model_dump())
        db.add(policy)
    else:
        for key, value in payload.model_dump().items():
            setattr(policy, key, value)
    record_event(db, organization_id, admin.id, "billing.policy.updated", policy.id)
    commit(db, "Billing policy could not be saved.")
    return expose(policy, "mode monthly_limit_paise hold_paise markup_bps fee_paise credit_order suspended")


@router.post("/platform/billing/provider-rates", status_code=201)
def create_rate(payload: RateData, db: Database, admin: PlatformAdmin):
    rate = ProviderRate(**payload.model_dump())
    db.add(rate)
    commit(db, "A rate already exists for this effective time.")
    return expose(rate, "id provider model unit price_microrupees effective_at")


@router.get("/platform/billing/organizations/{organization_id}/usage")
def internal_usage(organization_id: uuid.UUID, db: Database, admin: PlatformAdmin):
    return [expose(row, "id session_id operation provider model outcome quantities rate_snapshot cost_nanorupees created_at")
            for row in db.scalars(select(ProviderUsage).where(ProviderUsage.organization_id == organization_id)
                                  .order_by(ProviderUsage.created_at.desc()).limit(200))]


@router.get("/platform/billing/organizations/{organization_id}/summary")
def platform_billing_summary(
    organization_id: uuid.UUID, db: Database, admin: PlatformAdmin,
    period: str | None = Query(default=None, pattern=BILLING_PERIOD),
):
    period = period or current_period()
    start, end = period_bounds(period)
    provider_cost = 0
    unpriced = 0
    for item in usage_for_period(db, organization_id, period):
        provider_cost += item.cost_nanorupees or 0
        unpriced += item.cost_nanorupees is None
    totals = db.execute(select(PaymentEvent.event_type, func.sum(PaymentEvent.amount_paise))
                        .join(Checkout, Checkout.id == PaymentEvent.checkout_id)
                        .where(Checkout.organization_id == organization_id, PaymentEvent.created_at >= start, PaymentEvent.created_at < end)
                        .group_by(PaymentEvent.event_type)).all()
    events = dict(totals)
    return {
        "period": period, "provider_cost_nanorupees": provider_cost, "unpriced_requests": unpriced,
        "captured_paise": events.get("payment.captured", 0), "refunded_paise": events.get("refund.processed", 0),
    }


@router.post("/platform/billing/organizations/{organization_id}/usage/{usage_id}/reconcile")
def reconcile_usage(organization_id: uuid.UUID, usage_id: uuid.UUID, payload: ReconcileUsage, db: Database, admin: PlatformAdmin):
    organization_lock(db, organization_id)
    row = db.scalar(select(ProviderUsage).where(ProviderUsage.organization_id == organization_id, ProviderUsage.id == usage_id))
    if row is None:
        raise HTTPException(404, "Provider receipt not found.")
    if row.cost_nanorupees is not None:
        raise HTTPException(409, "An already-priced usage receipt cannot be replaced.")
    row.cost_nanorupees = payload.cost_nanorupees
    row.rate_snapshot = {**row.rate_snapshot, "source": "manual_reconciliation"}
    if row.session_id:
        attempt = db.scalar(select(AttemptBilling).where(AttemptBilling.session_id == row.session_id))
        if attempt and attempt.state == "needs_review":
            attempt.state = "reserved"
    record_event(db, organization_id, admin.id, "billing.usage.reconciled", row.id)
    commit(db, "Usage reconciliation could not be saved.")
    return {"status": "reconciled"}


@router.get("/organizations/{organization_id}/billing")
def billing_dashboard(
    organization_id: uuid.UUID, db: Database, user: CurrentUser, period: str | None = Query(default=None, pattern=BILLING_PERIOD),
):
    require_staff(db, organization_id, user.id, roles=BILLING_READERS)
    policy = db.scalar(select(BillingPolicy).where(BillingPolicy.organization_id == organization_id))
    period = period or current_period()
    attempts = db.scalars(select(AttemptBilling).where(
        AttemptBilling.organization_id == organization_id, AttemptBilling.period == period,
    )).all()
    lots = credit_lots(db, organization_id, now_utc())
    available = sum(max(0, balance) for _, balance in lots)
    accrued = sum(item.charge_paise for item in attempts)
    held = sum(item.hold_paise for item in attempts if item.state in {"reserved", "needs_review"})
    limit = policy.monthly_limit_paise if policy and policy.mode == "payg" else 0
    invoices = db.scalars(select(Invoice).where(Invoice.organization_id == organization_id).order_by(Invoice.period.desc()).limit(36))
    checkouts = db.scalars(select(Checkout).where(Checkout.organization_id == organization_id).order_by(Checkout.created_at.desc()).limit(100))
    offers = db.scalars(select(BillingOffer).where(BillingOffer.active.is_(True)).order_by(BillingOffer.price_paise).limit(100))
    quantities: dict[str, int] = {}
    for receipt in usage_for_period(db, organization_id, period):
        for unit, count in receipt.quantities.items():
            quantities[unit] = quantities.get(unit, 0) + count
    return {
        "period": period, "mode": policy.mode if policy else None, "suspended": policy.suspended if policy else False,
        "credits_available": available, "credits_consumed": sum(item.state == "settled" and item.mode == "credits" for item in attempts),
        "credit_lots": [{**expose(lot, "id kind expires_at"), "balance": balance} for lot, balance in lots],
        "spending_limit_paise": limit, "accrued_paise": accrued, "reserved_paise": held,
        "limit_warning": bool(limit and period == current_period() and (held + accrued) * 5 >= limit * 4),
        "provider_units": quantities, "billable_interviews": sum(item.state == "settled" for item in attempts),
        "invoices": [expose(item, "id period amount_paise paid_paise") for item in invoices],
        "offers": [offer_view(offer) for offer in offers], "checkouts": [checkout_view(row) for row in checkouts],
    }


@router.get("/organizations/{organization_id}/billing/usage.csv")
def export_usage(
    organization_id: uuid.UUID, db: Database, user: CurrentUser,
    period: str | None = Query(default=None, pattern=BILLING_PERIOD),
):
    require_staff(db, organization_id, user.id, roles=BILLING_READERS)
    period = period or current_period()
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["period", "campaign_id", "session_id", "service", "unit", "quantity"])
    for receipt in usage_for_period(db, organization_id, period):
        # Provider model IDs are operator-configured. Export a fixed provider label.
        for unit, quantity in receipt.quantities.items():
            writer.writerow([period, receipt.campaign_id, receipt.session_id, "Sarvam", unit, quantity])
    return Response(buffer.getvalue(), media_type="text/csv", headers={
        "Content-Disposition": f'attachment; filename="usage-{period}.csv"', "Cache-Control": "private, no-store",
    })


@router.post("/organizations/{organization_id}/billing/checkouts", status_code=201)
def create_checkout(organization_id: uuid.UUID, payload: CheckoutData, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles={OrganizationRole.OWNER}, lock=True)
    if bool(payload.offer_id) == bool(payload.invoice_id):
        raise HTTPException(422, "Select a credit package or an invoice.")
    existing = db.scalar(select(Checkout).where(Checkout.organization_id == organization_id, Checkout.request_id == payload.request_id))
    if existing:
        if existing.offer_id != payload.offer_id or existing.invoice_id != payload.invoice_id:
            raise HTTPException(409, "The checkout request ID is already assigned.")
        return checkout_view(existing)
    gateway = RazorpayGateway()
    if payload.offer_id:
        offer = db.get(BillingOffer, payload.offer_id)
        if offer is None or not offer.active:
            raise HTTPException(404, "Billing offer not found.")
        amount = offer.price_paise
        snapshot = {key: value for key, value in offer_view(offer).items() if key != "id"}
    else:
        invoice = db.scalar(select(Invoice).where(Invoice.organization_id == organization_id, Invoice.id == payload.invoice_id))
        if invoice is None:
            raise HTTPException(404, "Invoice not found.")
        amount = invoice.amount_paise - invoice.paid_paise
        if amount <= 0:
            raise HTTPException(409, "Invoice has no balance.")
        open_checkout = db.scalar(select(Checkout).where(
            Checkout.invoice_id == invoice.id, Checkout.status.in_(["creating", "pending", "failed"]),
        ).order_by(Checkout.created_at.desc()).limit(1))
        if open_checkout:
            return checkout_view(open_checkout)
        snapshot = {}
    checkout = Checkout(
        organization_id=organization_id, offer_id=payload.offer_id, invoice_id=payload.invoice_id, amount_paise=amount,
        request_id=payload.request_id, offer_snapshot=snapshot,
    )
    db.add(checkout)
    commit(db, "Checkout could not be created.")
    provider_order = gateway.create_order(checkout)
    organization_lock(db, organization_id)
    attach_provider_order(checkout, provider_order)
    commit(db, "Order link could not be confirmed.")
    return checkout_view(checkout)


@router.post("/platform/billing/checkouts/{checkout_id}/reconcile")
def reconcile_checkout(checkout_id: uuid.UUID, db: Database, admin: PlatformAdmin):
    checkout = db.get(Checkout, checkout_id)
    if checkout is None:
        raise HTTPException(404, "Checkout not found.")
    gateway = RazorpayGateway()
    if not checkout.provider_order_id:
        order = gateway.find_order(checkout)
        organization_lock(db, checkout.organization_id)
        attach_provider_order(checkout, order)
        commit(db, "Order could not be reconciled.")
    for payment in gateway.payments(checkout):
        if payment.get("status") == "captured":
            apply_provider_payment(db, f"reconcile:{payment['id']}", "payment.captured", payment)
    commit(db, "Payment could not be reconciled.")
    return checkout_view(checkout)


@router.post("/webhooks/razorpay")
async def razorpay_webhook(
    request: Request, db: Database, x_razorpay_signature: str = Header(max_length=128), x_razorpay_event_id: str = Header(max_length=180),
):
    raw = await request.body()
    if len(raw) > 262_144:
        raise HTTPException(413, "Webhook too large.")
    verify_webhook(raw, x_razorpay_signature)
    try:
        body = json.loads(raw)
        event_type = body["event"]
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(400, "Invalid webhook payload.") from exc
    if event_type not in {"payment.captured", "payment.failed", "refund.processed"}:
        return {"status": "ignored"}
    key = "refund" if event_type == "refund.processed" else "payment"
    try:
        entity = body["payload"][key]["entity"]
        if not isinstance(entity, dict):
            raise TypeError
    except (KeyError, TypeError) as exc:
        raise HTTPException(400, "Invalid provider entity.") from exc
    apply_provider_payment(db, x_razorpay_event_id, event_type, entity)
    commit(db, "Payment event could not be processed.")
    return {"status": "received"}


@router.post("/platform/billing/organizations/{organization_id}/invoices/{period}", status_code=201)
def close_invoice(
    organization_id: uuid.UUID, period: str, db: Database, admin: PlatformAdmin,
):
    try:
        if datetime.strptime(period, "%Y-%m").strftime("%Y-%m") != period:
            raise ValueError
    except ValueError as exc:
        raise HTTPException(422, "Expected a billing period in YYYY-MM format.") from exc
    invoice = build_invoice(db, organization_id, period)
    commit(db, "Invoice could not be closed.")
    return expose(invoice, "id period amount_paise paid_paise")


@router.get("/organizations/{organization_id}/billing/invoices/{invoice_id}/{file_format}")
def export_invoice(
    organization_id: uuid.UUID, invoice_id: uuid.UUID, file_format: Literal["csv", "pdf"], db: Database, user: CurrentUser,
):
    require_staff(db, organization_id, user.id, roles=BILLING_READERS)
    invoice = db.scalar(select(Invoice).where(Invoice.organization_id == organization_id, Invoice.id == invoice_id))
    if invoice is None:
        raise HTTPException(404, "Invoice not found.")
    lines = invoice.snapshot.get("lines", [])
    headers = {
        "Content-Disposition": f'attachment; filename="aiin-{invoice.period}.{file_format}"',
        "Cache-Control": "private, no-store",
    }
    if file_format == "csv":
        stream = io.StringIO()
        writer = csv.writer(stream)
        writer.writerow(["billing_period", "session_id", "billing_mode", "charge_inr"])
        for line in lines:
            writer.writerow([invoice.period, line["session_id"], line["mode"], f"{line['charge_paise'] / 100:.2f}"])
        return Response(stream.getvalue(), media_type="text/csv", headers=headers)
    with fitz.open() as pdf:
        for start in range(0, max(1, len(lines)), 34):
            page = pdf.new_page()
            page.insert_text((48, 62), "AiiN | Usage invoice", fontsize=22)
            page.insert_text((48, 88), f"Invoice {invoice.id}", fontsize=10)
            page.insert_text((48, 108), f"Billing month {invoice.period}     Amount INR {invoice.amount_paise / 100:.2f}", fontsize=12)
            page.insert_text((48, 132), f"Paid INR {invoice.paid_paise / 100:.2f}", fontsize=11)
            page.draw_rect(fitz.Rect(42, 145, 553, 167), color=None, fill=(0.94, 0.95, 0.97))
            for x, label in ((48, "Session"), (270, "Method"), (440, "Amount")):
                page.insert_text((x, 160), label, fontsize=10)
            for index, line in enumerate(lines[start:start + 34]):
                y = 184 + 17 * index
                page.insert_text((48, y), line["session_id"], fontsize=9)
                page.insert_text((270, y), line["mode"], fontsize=9)
                page.insert_text((440, y), f"INR {line['charge_paise'] / 100:.2f}", fontsize=9)
            page.insert_text((48, 805), f"Page {start // 34 + 1}", fontsize=9)
        return Response(pdf.tobytes(), media_type="application/pdf", headers=headers)
