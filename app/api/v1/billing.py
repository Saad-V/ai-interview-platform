import csv
import io
import json
import uuid
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Annotated, Literal

import fitz
from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from pydantic import AwareDatetime, BaseModel, Field, StringConstraints
from sqlalchemy import exists, func, select

from app.api.v1.organizations import CurrentUser, Database, PlatformAdmin, commit, record_event, require_staff
from app.core.config import settings
from app.models.commerce import (
    AttemptBilling, BillingOffer, BillingPolicy, Checkout, CreditLot, Invoice,
    OrganizationPeriodCost, PaymentEvent, ProviderRate, ProviderUsage,
)
from app.models.interview_session import InterviewSession
from app.models.organization import Organization, OrganizationRole, OrganizationStudent
from app.models.scheduling import RoundCapacity
from app.services.billing import (
    NANORUPEES_PER_PAISE, build_invoice, credit_lots, current_period, now_utc, organization_lock,
    overdue_payg_invoice, payg_round_holds, period_bounds, period_usage_filter, statement_credits, usage_for_period,
)
from app.services.payments import RazorpayGateway, apply_provider_payment, attach_provider_order, reconcile_payment, verify_webhook
from app.services.checkout_lifecycle import OPEN_CHECKOUT_STATUSES, checkout_deadline, checkout_status, open_checkout_filter
from app.services.subscriptions import (
    create_term, get_term, renewal_terms, subscription_views, successor_checkout, term_for_checkout,
)

router = APIRouter(tags=["Commercial billing"])
BILLING_PERIOD = r"^\d{4}-(0[1-9]|1[0-2])$"
BILLING_READERS = {OrganizationRole.OWNER, OrganizationRole.ADMINISTRATOR}
BILLING_POLICY_FIELDS = "mode monthly_limit_paise hold_paise markup_bps fee_paise credit_order suspended overdue_grace_days"


class OfferData(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    months: Literal[0, 1, 6, 12]
    credits: int = Field(ge=1, le=1_000_000)
    price_paise: int = Field(ge=100, le=1_000_000_000)
    validity_days: int = Field(default=365, ge=1, le=3650)
    active: bool = True


class PolicyData(BaseModel):
    mode: Literal["credits", "payg"]
    monthly_limit_paise: int = Field(default=0, ge=0, le=1_000_000_000)
    hold_paise: int = Field(default=0, ge=0, le=1_000_000_000)
    markup_bps: int = Field(default=0, ge=0, le=100_000)
    fee_paise: int = Field(default=0, ge=0, le=10_000_000)
    suspended: bool = False
    credit_order: Literal["subscription_first", "earliest_expiry"] = "subscription_first"
    overdue_grace_days: int | None = Field(default=None, ge=0, le=90)


class RateData(BaseModel):
    provider: Literal["sarvam", "inworld"] = "sarvam"
    model: str = Field(min_length=1, max_length=100)
    unit: Literal["input_tokens", "cached_input_tokens", "output_tokens", "stt_seconds", "tts_characters", "embedding_tokens", "document_pages"]
    price_microrupees: int = Field(ge=0, le=1_000_000_000_000_000)
    effective_at: AwareDatetime


class CheckoutData(BaseModel):
    request_id: uuid.UUID
    offer_id: uuid.UUID | None = None
    invoice_id: uuid.UUID | None = None
    renewal_of_id: uuid.UUID | None = None


class RenewalPreference(BaseModel):
    cancel_at_term_end: bool


class ReconcileUsage(BaseModel):
    cost_nanorupees: int = Field(ge=0, le=1_000_000_000_000_000)


class OverheadData(BaseModel):
    overhead_paise: int = Field(ge=0, le=100_000_000_000)


def expose(row, keys):
    return {key: getattr(row, key) for key in keys.split()}


def offer_view(row):
    return expose(row, "id name months credits price_paise validity_days active")


def checkout_view(row):
    result = expose(row, "id offer_id invoice_id amount_paise provider_order_id status refunded_paise created_at")
    status = checkout_status(row)
    result["status"] = status
    result["expires_at"] = checkout_deadline(row)
    result["public_key"] = settings.razorpay_key_id if row.provider_order_id and status in OPEN_CHECKOUT_STATUSES else None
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


@router.get("/platform/billing/organizations/{organization_id}/policy")
def get_policy(organization_id: uuid.UUID, db: Database, admin: PlatformAdmin):
    policy = db.scalar(select(BillingPolicy).where(BillingPolicy.organization_id == organization_id))
    return expose(policy, BILLING_POLICY_FIELDS) if policy else None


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
    return expose(policy, BILLING_POLICY_FIELDS)


@router.post("/platform/billing/provider-rates", status_code=201)
def create_rate(payload: RateData, db: Database, admin: PlatformAdmin):
    rate = ProviderRate(**payload.model_dump())
    db.add(rate)
    commit(db, "A rate already exists for this effective time.")
    return expose(rate, "id provider model unit price_microrupees effective_at")


@router.get("/platform/billing/organizations/{organization_id}/usage")
def internal_usage(
    organization_id: uuid.UUID, db: Database, admin: PlatformAdmin,
    period: str | None = Query(default=None, pattern=BILLING_PERIOD),
    unpriced_only: bool = False,
):
    query = select(ProviderUsage)
    if period:
        query = query.outerjoin(AttemptBilling, AttemptBilling.session_id == ProviderUsage.session_id).where(
            period_usage_filter(organization_id, period),
        )
    else:
        query = query.where(ProviderUsage.organization_id == organization_id)
    if unpriced_only:
        query = query.where(ProviderUsage.cost_nanorupees.is_(None))
    return [expose(row, "id session_id operation provider model outcome quantities rate_snapshot cost_nanorupees created_at")
            for row in db.scalars(query.order_by(ProviderUsage.created_at.desc(), ProviderUsage.id).limit(200))]


@router.get("/platform/billing/organizations/{organization_id}/summary")
def platform_billing_summary(
    organization_id: uuid.UUID, db: Database, admin: PlatformAdmin,
    period: str | None = Query(default=None, pattern=BILLING_PERIOD),
):
    return profitability(db, organization_id, period or current_period())


def profitability(db, organization_id, period):
    period = period or current_period()
    start, end = period_bounds(period)
    provider_costs = db.execute(select(
        ProviderUsage.operation, ProviderUsage.model,
        func.coalesce(func.sum(ProviderUsage.cost_nanorupees), 0),
        func.count().filter(ProviderUsage.cost_nanorupees.is_(None)),
    ).select_from(ProviderUsage).outerjoin(
        AttemptBilling, AttemptBilling.session_id == ProviderUsage.session_id,
    ).where(period_usage_filter(organization_id, period)).group_by(ProviderUsage.operation, ProviderUsage.model)).all()
    costs_by_operation = {}
    costs_by_model = {}
    for operation, model, cost, missing_rates in provider_costs:
        costs_by_operation[operation] = costs_by_operation.get(operation, 0) + cost
        model_totals = costs_by_model.setdefault(model, {"cost_nanorupees": 0, "unpriced_requests": 0})
        model_totals["cost_nanorupees"] += cost
        model_totals["unpriced_requests"] += missing_rates
    provider_cost = sum(costs_by_operation.values())
    unpriced = sum(totals["unpriced_requests"] for totals in costs_by_model.values())
    totals = db.execute(select(PaymentEvent.event_type, func.sum(PaymentEvent.amount_paise))
                        .join(Checkout, Checkout.id == PaymentEvent.checkout_id)
                        .where(Checkout.organization_id == organization_id, PaymentEvent.created_at >= start, PaymentEvent.created_at < end)
                        .group_by(PaymentEvent.event_type)).all()
    events = dict(totals)
    captured = events.get("payment.captured", 0)
    refunded = events.get("refund.processed", 0)
    invoiced, paid = db.execute(select(
        func.coalesce(func.sum(Invoice.amount_paise), 0), func.coalesce(func.sum(Invoice.paid_paise), 0),
    ).where(Invoice.organization_id == organization_id, Invoice.period == period)).one()
    pending, review, settled, payg = db.execute(select(
        func.count().filter(AttemptBilling.state == "reserved"),
        func.count().filter(AttemptBilling.state == "needs_review"),
        func.count().filter(AttemptBilling.state == "settled"),
        func.coalesce(func.sum(AttemptBilling.charge_paise).filter(AttemptBilling.state == "settled"), 0),
    ).select_from(AttemptBilling).where(
        AttemptBilling.organization_id == organization_id, AttemptBilling.period == period,
    )).one()
    allocations = {"subscription": Decimal(0), "recharge": Decimal(0)}
    purchases = db.execute(select(
        CreditLot.kind, Checkout.amount_paise, Checkout.refunded_paise,
        func.max(Checkout.offer_snapshot["credits"].as_integer()), func.count(),
    ).select_from(AttemptBilling).join(CreditLot, CreditLot.id == AttemptBilling.lot_id).join(
        Checkout, Checkout.id == CreditLot.checkout_id,
    ).where(
        AttemptBilling.organization_id == organization_id, AttemptBilling.period == period,
        AttemptBilling.state == "settled", AttemptBilling.mode == "credits", Checkout.amount_paise > 0,
    ).group_by(CreditLot.id, CreditLot.kind, Checkout.amount_paise, Checkout.refunded_paise))
    for kind, original, returned, credits, count in purchases:
        retained_credits = credits - credits * returned // original
        if retained_credits:
            allocations[kind] += Decimal((original - returned) * count) / retained_credits
    subscription = int(allocations["subscription"].quantize(Decimal(1), rounding=ROUND_HALF_UP))
    recharge = int(allocations["recharge"].quantize(Decimal(1), rounding=ROUND_HALF_UP))
    estimated = payg + subscription + recharge
    provider_payg_cost = db.scalar(select(func.coalesce(func.sum(ProviderUsage.cost_nanorupees), 0))
                                   .join(AttemptBilling, AttemptBilling.session_id == ProviderUsage.session_id)
                                   .where(ProviderUsage.organization_id == organization_id, AttemptBilling.period == period,
                                          AttemptBilling.mode == "payg", AttemptBilling.state == "settled"))
    overhead = db.scalar(select(OrganizationPeriodCost.overhead_paise).where(
        OrganizationPeriodCost.organization_id == organization_id, OrganizationPeriodCost.period == period,
    ))
    missing_receipts = db.scalar(select(func.count()).select_from(AttemptBilling).where(
        AttemptBilling.organization_id == organization_id, AttemptBilling.period == period,
        AttemptBilling.state == "settled",
        ~exists(select(1).where(
            ProviderUsage.organization_id == organization_id, ProviderUsage.session_id == AttemptBilling.session_id,
        )),
    ))
    return {
        "period": period, "provider_cost_nanorupees": provider_cost, "unpriced_requests": unpriced,
        "captured_paise": captured, "refunded_paise": refunded, "net_collected_paise": captured - refunded,
        "cash_less_provider_cost_nanorupees": (captured - refunded) * NANORUPEES_PER_PAISE - provider_cost,
        "invoiced_paise": invoiced, "invoice_paid_paise": paid,
        "reserved_attempts": pending, "attempts_needing_review": review,
        "settled_attempts": settled, "attempts_without_receipts": missing_receipts,
        "payg_accrued_paise": payg, "subscription_allocated_paise": subscription,
        "recharge_allocated_paise": recharge, "estimated_sales_paise": estimated, "overhead_paise": overhead,
        "payg_markup_and_fees_nanorupees": payg * NANORUPEES_PER_PAISE - provider_payg_cost,
        "cost_per_settled_interview_nanorupees": (
            (provider_cost + overhead * NANORUPEES_PER_PAISE) // settled
            if overhead is not None and settled and not unpriced and not pending and not review and not missing_receipts else None
        ),
        "estimated_margin_nanorupees": (
            (estimated - overhead) * NANORUPEES_PER_PAISE - provider_cost
            if overhead is not None and not unpriced and not pending and not review and not missing_receipts else None
        ),
        "provider_cost_by_operation_nanorupees": costs_by_operation,
        "provider_cost_by_model": costs_by_model,
    }


@router.get("/platform/billing/portfolio")
def billing_portfolio(db: Database, admin: PlatformAdmin,
                      period: str | None = Query(default=None, pattern=BILLING_PERIOD),
                      offset: int = Query(default=0, ge=0)):
    period = period or current_period()
    start, end = period_bounds(period)
    active = select(InterviewSession.organization_id).where(
        InterviewSession.organization_id.is_not(None), InterviewSession.created_at >= start, InterviewSession.created_at < end,
    ).distinct().subquery()
    attempts, completed = db.execute(select(
        func.count(), func.count().filter(InterviewSession.status == "COMPLETED"),
    ).select_from(InterviewSession).where(InterviewSession.organization_id.is_not(None),
                                          InterviewSession.created_at >= start, InterviewSession.created_at < end)).one()
    organizations = db.scalars(select(Organization).where(Organization.created_at < end)
                               .order_by(Organization.name, Organization.id).offset(offset).limit(21)).all()
    return {
        "period": period,
        "organizations_created": db.scalar(select(func.count()).select_from(Organization).where(
            Organization.created_at >= start, Organization.created_at < end,
        )),
        "monthly_active_organizations": db.scalar(select(func.count()).select_from(active)),
        "students_added": db.scalar(select(func.count()).select_from(OrganizationStudent).where(
            OrganizationStudent.created_at >= start, OrganizationStudent.created_at < end,
        )),
        "student_records": db.scalar(select(func.count()).select_from(OrganizationStudent).where(
            OrganizationStudent.created_at < end,
        )),
        "interviews": attempts, "completed": completed,
        "items": [{"organization_id": org.id, "name": org.name, **profitability(db, org.id, period)} for org in organizations[:20]],
        "next_offset": offset + 20 if len(organizations) > 20 else None,
    }


@router.put("/platform/billing/organizations/{organization_id}/summary/{period}/overhead")
def set_monthly_overhead(
    organization_id: uuid.UUID, period: str, payload: OverheadData, db: Database, admin: PlatformAdmin,
):
    period_bounds(period)
    organization_lock(db, organization_id)
    row = db.scalar(select(OrganizationPeriodCost).where(
        OrganizationPeriodCost.organization_id == organization_id, OrganizationPeriodCost.period == period,
    ))
    if row is None:
        row = OrganizationPeriodCost(organization_id=organization_id, period=period)
        db.add(row)
    row.overhead_paise = payload.overhead_paise
    db.flush()
    record_event(db, organization_id, admin.id, "billing.overhead.set", row.id)
    commit(db, "Overhead could not be saved.")
    return {"overhead_paise": row.overhead_paise}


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
        attempt = db.scalar(select(AttemptBilling).where(
            AttemptBilling.session_id == row.session_id, AttemptBilling.organization_id == organization_id,
        ))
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
    completed = db.scalar(select(func.count()).select_from(AttemptBilling).join(
        InterviewSession, InterviewSession.id == AttemptBilling.session_id,
    ).where(
        AttemptBilling.organization_id == organization_id, AttemptBilling.period == period,
        InterviewSession.status == "COMPLETED",
    ))
    lots = credit_lots(db, organization_id, now_utc())
    available = sum(max(0, balance) for _, balance in lots)
    available_lot_ids = [lot.id for lot, _ in lots]
    round_credit_holds = db.scalar(select(func.coalesce(func.sum(RoundCapacity.remaining), 0)).where(
        RoundCapacity.organization_id == organization_id, RoundCapacity.lot_id.in_(available_lot_ids),
    ))
    attempt_credit_holds = db.scalar(select(func.count()).select_from(AttemptBilling).where(
        AttemptBilling.organization_id == organization_id, AttemptBilling.lot_id.in_(available_lot_ids),
        AttemptBilling.state == "reserved", AttemptBilling.mode == "credits",
    ))
    accrued = sum(item.charge_paise for item in attempts)
    scheduled_hold = payg_round_holds(db, organization_id, period)
    held = scheduled_hold + sum(item.hold_paise for item in attempts if item.state in {"reserved", "needs_review"})
    limit = policy.monthly_limit_paise if policy and policy.mode == "payg" else 0
    invoices = db.scalars(select(Invoice).where(Invoice.organization_id == organization_id).order_by(Invoice.period.desc()).limit(36))
    checkouts = db.scalars(select(Checkout).where(Checkout.organization_id == organization_id).order_by(Checkout.created_at.desc()).limit(100))
    offers = db.scalars(select(BillingOffer).where(BillingOffer.active.is_(True)).order_by(BillingOffer.price_paise).limit(100))
    quantities: dict[str, int] = {}
    for receipt in usage_for_period(db, organization_id, period):
        for unit, count in receipt.quantities.items():
            quantities[unit] = quantities.get(unit, 0) + count
    closed = db.scalar(select(Invoice).where(Invoice.organization_id == organization_id, Invoice.period == period))
    return {
        "period": period, "mode": policy.mode if policy else None, "suspended": policy.suspended if policy else False,
        "payment_test_mode": (settings.razorpay_key_id or "").startswith("rzp_test_"),
        "credits_available": available, "credits_consumed": sum(item.state == "settled" and item.mode == "credits" for item in attempts),
        "credits_held_for_rounds": round_credit_holds, "credits_held_for_attempts": attempt_credit_holds,
        "credit_lots": [{**expose(lot, "id kind expires_at"), "balance": balance} for lot, balance in lots],
        "spending_limit_paise": limit, "accrued_paise": accrued, "reserved_paise": held,
        "scheduled_reserved_paise": scheduled_hold,
        "statement": {
            "closed": bool(closed), "invoice_id": closed.id if closed else None,
            "credits": (closed.snapshot.get("credits") if closed else None) or statement_credits(db, organization_id, period),
            "amount_payable_paise": max(0, closed.amount_paise - closed.paid_paise) if closed else None,
        },
        "payg_payment_overdue": overdue_payg_invoice(db, policy),
        "limit_reached": bool(limit and period == current_period() and held + accrued >= limit),
        "limit_warning": bool(limit and period == current_period() and (held + accrued) * 5 >= limit * 4),
        "provider_units": closed.snapshot.get("provider_units", quantities) if closed else quantities,
        "billable_interviews": sum(item.state == "settled" for item in attempts),
        "unsettled_interviews": sum(item.state in {"reserved", "needs_review"} for item in attempts),
        "campaign_attempts": len(attempts), "completed_campaign_attempts": completed,
        "invoices": [{**expose(item, "id period amount_paise paid_paise"),
                      "billable_interviews": item.snapshot.get("billable_interviews"),
                      "credits_consumed": item.snapshot.get("credits_consumed")} for item in invoices],
        "offers": [offer_view(offer) for offer in offers], "checkouts": [checkout_view(row) for row in checkouts],
        "subscriptions": subscription_views(db, organization_id),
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


@router.get("/organizations/{organization_id}/billing/statement.csv")
def export_statement(
    organization_id: uuid.UUID, db: Database, user: CurrentUser,
    period: str | None = Query(default=None, pattern=BILLING_PERIOD),
):
    data = billing_dashboard(organization_id, db, user, period)
    period = data["period"]
    statement = data["statement"]
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["period", "section", "metric", "value"])
    writer.writerow([period, "statement", "status", "closed" if statement["closed"] else "open"])
    for field in ("campaign_attempts", "completed_campaign_attempts", "billable_interviews", "credits_consumed", "accrued_paise"):
        writer.writerow([period, "statement", field, data[field]])
    writer.writerow([period, "statement", "amount_payable_paise", statement["amount_payable_paise"]])
    for kind, credits in statement["credits"].items():
        for field, value in credits.items():
            writer.writerow([period, kind, field, value])
    return Response(buffer.getvalue(), media_type="text/csv", headers={
        "Content-Disposition": f'attachment; filename="statement-{period}.csv"', "Cache-Control": "private, no-store",
    })


@router.post("/organizations/{organization_id}/billing/checkouts", status_code=201)
def create_checkout(organization_id: uuid.UUID, payload: CheckoutData, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles={OrganizationRole.OWNER}, lock=True)
    if sum(bool(value) for value in (payload.offer_id, payload.invoice_id, payload.renewal_of_id)) != 1:
        raise HTTPException(422, "Select a package, subscription renewal, or invoice.")
    existing = db.scalar(select(Checkout).where(Checkout.organization_id == organization_id, Checkout.request_id == payload.request_id))
    if existing:
        existing_term = term_for_checkout(db, existing)
        predecessor = existing_term.renewed_from_id if existing_term else None
        if predecessor != payload.renewal_of_id or (not predecessor and existing.offer_id != payload.offer_id) or existing.invoice_id != payload.invoice_id:
            raise HTTPException(409, "The checkout request ID is already assigned.")
        return checkout_view(existing)
    parent = None
    if payload.renewal_of_id:
        parent, offer = renewal_terms(db, organization_id, payload.renewal_of_id)
        earlier = successor_checkout(db, parent)
        if earlier:
            return checkout_view(earlier)
    else:
        offer = db.get(BillingOffer, payload.offer_id) if payload.offer_id else None
    if payload.offer_id or parent:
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
            Checkout.invoice_id == invoice.id, open_checkout_filter(now_utc()),
        ).order_by(Checkout.created_at.desc()).limit(1))
        if open_checkout:
            return checkout_view(open_checkout)
        snapshot = {}
    checkout = Checkout(
        organization_id=organization_id, offer_id=offer.id if offer else None, invoice_id=payload.invoice_id, amount_paise=amount,
        request_id=payload.request_id, offer_snapshot=snapshot,
    )
    gateway = RazorpayGateway()
    db.add(checkout)
    if offer and offer.months:
        db.flush([checkout])
        create_term(db, checkout, renewed_from=parent)
    commit(db, "Checkout could not be created.")
    provider_order = gateway.create_order(checkout)
    organization_lock(db, organization_id)
    db.refresh(checkout, with_for_update=True)
    attach_provider_order(checkout, provider_order)
    commit(db, "Order link could not be confirmed.")
    return checkout_view(checkout)


@router.post("/platform/billing/checkouts/{checkout_id}/reconcile")
def reconcile_checkout(checkout_id: uuid.UUID, db: Database, admin: PlatformAdmin):
    checkout = db.get(Checkout, checkout_id)
    if checkout is None:
        raise HTTPException(404, "Checkout not found.")
    reconcile_payment(db, checkout, RazorpayGateway())
    commit(db, "Payment could not be reconciled.")
    return checkout_view(checkout)


@router.post("/organizations/{organization_id}/billing/checkouts/{checkout_id}/refresh")
def refresh_checkout(organization_id: uuid.UUID, checkout_id: uuid.UUID, db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles={OrganizationRole.OWNER})
    checkout = db.scalar(select(Checkout).where(Checkout.id == checkout_id, Checkout.organization_id == organization_id))
    if checkout is None:
        raise HTTPException(404, "Checkout not found.")
    if checkout.status in OPEN_CHECKOUT_STATUSES or (checkout.status == "expired" and checkout.provider_order_id):
        reconcile_payment(db, checkout, RazorpayGateway())
        commit(db, "Payment could not be confirmed.")
    return checkout_view(checkout)


@router.patch("/organizations/{organization_id}/billing/subscriptions/{term_id}")
def set_renewal_preference(organization_id: uuid.UUID, term_id: uuid.UUID, payload: RenewalPreference,
                           db: Database, user: CurrentUser):
    require_staff(db, organization_id, user.id, roles={OrganizationRole.OWNER}, lock=True)
    term = get_term(db, organization_id, term_id)
    if not term.starts_at or term.cancelled_at or successor_checkout(db, term):
        raise HTTPException(409, "A renewal already exists or the subscription is unavailable.")
    if term.cancel_at_term_end != payload.cancel_at_term_end:
        term.cancel_at_term_end = payload.cancel_at_term_end
        record_event(db, organization_id, user.id, "billing.renewal_preference.updated", term.id)
        commit(db, "Renewal preference could not be saved.")
    return {"cancel_at_term_end": term.cancel_at_term_end}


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
        for start in range(0, max(1, len(lines)), 29):
            page = pdf.new_page()
            page.insert_text((48, 62), "AiiN | Usage invoice", fontsize=22)
            page.insert_text((48, 88), f"Invoice {invoice.id}", fontsize=10)
            page.insert_text((48, 108), f"Billing month {invoice.period}     Amount INR {invoice.amount_paise / 100:.2f}", fontsize=12)
            page.insert_text((48, 132), f"Paid INR {invoice.paid_paise / 100:.2f}", fontsize=11)
            page.insert_text((48, 152), f"Amount payable INR {max(0, invoice.amount_paise - invoice.paid_paise) / 100:.2f}", fontsize=11)
            for index, (kind, values) in enumerate(invoice.snapshot.get("credits", {}).items()):
                page.insert_text((48, 173 + 17 * index),
                                 f"{kind.title()} credits: {values['purchased']} purchased, {values['refunded']} refunded, {values['available']} available at close.", fontsize=9)
            page.insert_text((48, 205), f"Interviews billed {invoice.snapshot.get('billable_interviews', len(lines))} · Credits used {invoice.snapshot.get('credits_consumed', 0)}", fontsize=9)
            page.draw_rect(fitz.Rect(42, 222, 553, 244), color=None, fill=(0.94, 0.95, 0.97))
            for x, label in ((48, "Session"), (270, "Method"), (440, "Amount")):
                page.insert_text((x, 237), label, fontsize=10)
            for index, line in enumerate(lines[start:start + 29]):
                y = 260 + 17 * index
                page.insert_text((48, y), line["session_id"], fontsize=9)
                page.insert_text((270, y), line["mode"], fontsize=9)
                page.insert_text((440, y), f"INR {line['charge_paise'] / 100:.2f}", fontsize=9)
            page.insert_text((48, 805), f"Page {start // 29 + 1}", fontsize=9)
        return Response(pdf.tobytes(), media_type="application/pdf", headers=headers)
