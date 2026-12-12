import calendar
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import and_, exists, func, or_, select, union
from sqlalchemy.orm import Session

from app.core.enums import InterviewStatus
from app.core.config import settings
from app.models.campaign import CampaignAttempt
from app.models.commerce import AttemptBilling, BillingPolicy, CreditEntry, CreditLot, Invoice, ProviderUsage
from app.models.interview_session import InterviewSession
from app.models.integrations import StatementEmail
from app.models.organization import Organization
from app.models.report import Report
from app.models.scheduling import RoundCapacity

BILLING_TZ = ZoneInfo("Asia/Kolkata")
NANORUPEES_PER_PAISE = 10_000_000


def now_utc():
    return datetime.now(timezone.utc)


def aware(value: datetime):
    # SQLite-backed tests return naive datetimes for timezone-aware columns.
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def current_period(at: datetime | None = None) -> str:
    return aware(at or now_utc()).astimezone(BILLING_TZ).strftime("%Y-%m")


def add_months(at: datetime, months: int) -> datetime:
    year, month = divmod(at.year * 12 + at.month - 1 + months, 12)
    day = min(at.day, calendar.monthrange(year, month + 1)[1])
    return at.replace(year=year, month=month + 1, day=day)


def period_bounds(period: str):
    try:
        start = datetime.strptime(period, "%Y-%m").replace(tzinfo=BILLING_TZ)
        return start.astimezone(timezone.utc), add_months(start, 1).astimezone(timezone.utc)
    except (ValueError, OverflowError) as exc:
        raise HTTPException(422, "Invalid billing period.") from exc


def period_usage_filter(organization_id: uuid.UUID, period: str):
    start, end = period_bounds(period)
    return and_(
        ProviderUsage.organization_id == organization_id,
        or_(
            AttemptBilling.period == period,
            and_(AttemptBilling.id.is_(None), ProviderUsage.created_at >= start, ProviderUsage.created_at < end),
        ),
    )


def usage_for_period(db: Session, organization_id: uuid.UUID, period: str):
    return db.scalars(
        select(ProviderUsage)
        .outerjoin(AttemptBilling, AttemptBilling.session_id == ProviderUsage.session_id)
        .where(period_usage_filter(organization_id, period))
        .order_by(ProviderUsage.created_at, ProviderUsage.id)
    )


def organization_lock(db: Session, organization_id: uuid.UUID):
    organization = db.scalar(select(Organization).where(Organization.id == organization_id).with_for_update())
    if organization is None:
        raise HTTPException(404, "Organization not found.")
    return organization


def credit_lots(db: Session, organization_id: uuid.UUID, now: datetime):
    balance = func.coalesce(func.sum(CreditEntry.delta), 0)
    return db.execute(
        select(CreditLot, balance)
        .outerjoin(CreditEntry, CreditEntry.lot_id == CreditLot.id)
        .where(
            CreditLot.organization_id == organization_id, CreditLot.starts_at <= now, CreditLot.expires_at > now,
        )
        .group_by(CreditLot.id)
        .order_by(CreditLot.expires_at, CreditLot.id)
    ).all()


def payg_committed(db, organization_id, period):
    held = db.scalar(select(func.coalesce(func.sum(AttemptBilling.hold_paise), 0)).where(
        AttemptBilling.organization_id == organization_id, AttemptBilling.period == period,
        AttemptBilling.state.in_(["reserved", "needs_review"]), AttemptBilling.mode == "payg",
    ))
    charged = db.scalar(select(func.coalesce(func.sum(AttemptBilling.charge_paise), 0)).where(
        AttemptBilling.organization_id == organization_id, AttemptBilling.period == period,
    ))
    return held + charged + payg_round_holds(db, organization_id, period)


def payg_round_holds(db, organization_id, period):
    return db.scalar(select(func.coalesce(func.sum(RoundCapacity.remaining * RoundCapacity.hold_paise), 0)).where(
        RoundCapacity.organization_id == organization_id, RoundCapacity.period == period,
    ))


def overdue_payg_invoice(db, policy, at=None):
    if not policy or policy.mode != "payg" or policy.overdue_grace_days is None:
        return False
    cutoff = (at or now_utc()) - timedelta(days=policy.overdue_grace_days)
    return db.scalar(select(Invoice.id).where(
        Invoice.organization_id == policy.organization_id, Invoice.amount_paise > Invoice.paid_paise,
        Invoice.created_at <= cutoff,
    ).limit(1)) is not None


def billing_policy(db, organization_id):
    policy = db.scalar(select(BillingPolicy).where(BillingPolicy.organization_id == organization_id))
    if policy is None or policy.suspended:
        raise HTTPException(402, "Campaign billing is inactive for this organization.")
    if overdue_payg_invoice(db, policy):
        raise HTTPException(402, "Pay the overdue invoice to resume PAYG interviews.")
    return policy


def reserve_attempt(db: Session, organization_id: uuid.UUID, session_id: uuid.UUID):
    # The campaign attempt creator locks the organization before allocating.
    policy = billing_policy(db, organization_id)
    cycle = current_period()
    billing = AttemptBilling(
        organization_id=organization_id, session_id=session_id, period=cycle, mode=policy.mode,
        hold_paise=policy.hold_paise if policy.mode == "payg" else 0,
        markup_bps=policy.markup_bps, fee_paise=policy.fee_paise,
    )
    if policy.mode == "credits":
        lots = [(lot, balance) for lot, balance in credit_lots(db, organization_id, now_utc()) if balance > 0]
        if policy.credit_order == "subscription_first":
            lots.sort(key=lambda item: item[0].kind != "subscription")
        if not lots:
            raise HTTPException(402, "No interview credits are available.")
        lot = lots[0][0]
        billing.lot_id = lot.id
        db.add(CreditEntry(lot_id=lot.id, session_id=session_id, event_key=f"{session_id}:reserve", kind="reserve", delta=-1))
    else:
        if payg_committed(db, organization_id, cycle) + policy.hold_paise > policy.monthly_limit_paise:
            raise HTTPException(402, "This interview would exceed the organization's monthly spending limit.")
    db.add(billing)


def charge_paise(cost_nanorupees: int, markup_bps: int, fee_paise: int) -> int:
    base = Decimal(cost_nanorupees) / NANORUPEES_PER_PAISE
    return int((base * (Decimal(10000 + markup_bps) / 10000)).quantize(Decimal(1), rounding=ROUND_HALF_UP)) + fee_paise


def settle_attempt(db: Session, billing: AttemptBilling, attempt: CampaignAttempt | None, session: InterviewSession):
    if billing.state != "reserved":
        return
    if billing.mode == "credits" and session.status == InterviewStatus.COMPLETED:
        db.add(CreditEntry(lot_id=billing.lot_id, session_id=session.id, event_key=f"{session.id}:settle", kind="settle", delta=0))
        billing.state = "settled"
        if attempt:
            attempt.state = "completed"
        return
    if session.status == InterviewStatus.COMPLETED:
        report = db.scalar(select(Report).where(Report.interview_session_id == session.id))
        if report is None or (report.report_json or {}).get("report_status") not in {"COMPLETED", "PARTIAL", "FAILED"}:
            return
        receipts = db.scalars(select(ProviderUsage).where(ProviderUsage.session_id == session.id)).all()
        if not receipts or any(receipt.cost_nanorupees is None for receipt in receipts):
            billing.state = "needs_review"
        else:
            billing.charge_paise = charge_paise(sum(receipt.cost_nanorupees for receipt in receipts), billing.markup_bps, billing.fee_paise)
            billing.state = "settled"
        if attempt:
            attempt.state = "completed"
        return
    if session.status == InterviewStatus.FAILED or aware(attempt.created_at if attempt else session.created_at) + timedelta(hours=24) <= now_utc():
        if billing.lot_id is not None:
            db.add(CreditEntry(lot_id=billing.lot_id, session_id=session.id, event_key=f"{session.id}:release", kind="release", delta=1))
        billing.state = "released"
        if attempt:
            attempt.state = "abandoned"
            attempt.abandoned_at = now_utc()
        session.status = InterviewStatus.FAILED


def reconcile_organization(db: Session, organization_id: uuid.UUID):
    organization_lock(db, organization_id)
    rows = db.execute(
        select(AttemptBilling, CampaignAttempt, InterviewSession)
        .join(InterviewSession, InterviewSession.id == AttemptBilling.session_id)
        .outerjoin(CampaignAttempt, CampaignAttempt.session_id == AttemptBilling.session_id)
        .where(AttemptBilling.organization_id == organization_id, AttemptBilling.state == "reserved")
        .with_for_update(of=InterviewSession)
    ).all()
    for billing, attempt, session in rows:
        settle_attempt(db, billing, attempt, session)


def statement_credits(db, organization_id, period):
    start, end = period_bounds(period)
    activity = select(CreditLot.kind, CreditEntry.kind, func.sum(CreditEntry.delta)).join(
        CreditEntry, CreditEntry.lot_id == CreditLot.id,
    ).where(CreditLot.organization_id == organization_id, CreditEntry.created_at >= start, CreditEntry.created_at < end,
            CreditEntry.kind.in_(["grant", "refund"])).group_by(CreditLot.kind, CreditEntry.kind)
    amounts = {(lot, event): amount for lot, event, amount in db.execute(activity)}
    at = min(now_utc(), end - timedelta(microseconds=1))
    balances = db.execute(select(CreditLot.kind, func.coalesce(func.sum(CreditEntry.delta), 0)).outerjoin(
        CreditEntry, and_(CreditEntry.lot_id == CreditLot.id, CreditEntry.created_at <= at),
    ).where(CreditLot.organization_id == organization_id, CreditLot.starts_at <= at, CreditLot.expires_at > at)
      .group_by(CreditLot.id, CreditLot.kind)).all()
    return {kind: {
        "purchased": amounts.get((kind, "grant"), 0),
        "refunded": -amounts.get((kind, "refund"), 0),
        "available": sum(max(balance, 0) for lot_kind, balance in balances if lot_kind == kind),
    } for kind in ("subscription", "recharge")}


def periods_ready_to_close(db):
    def month(column):
        if db.bind.dialect.name == "sqlite":
            return func.strftime("%Y-%m", column, "+330 minutes")
        return func.to_char(func.timezone(str(BILLING_TZ), column), "YYYY-MM")

    activity = union(
        select(AttemptBilling.organization_id, AttemptBilling.period).where(AttemptBilling.state == "settled"),
        select(CreditLot.organization_id, month(CreditEntry.created_at).label("period"))
        .join(CreditEntry, CreditEntry.lot_id == CreditLot.id).where(CreditEntry.kind.in_(["grant", "refund"])),
        select(ProviderUsage.organization_id, month(ProviderUsage.created_at).label("period"))
        .outerjoin(AttemptBilling, AttemptBilling.session_id == ProviderUsage.session_id)
        .where(ProviderUsage.organization_id.is_not(None), AttemptBilling.id.is_(None)),
    ).subquery()
    return db.execute(select(activity.c.organization_id, activity.c.period).where(
        activity.c.period < current_period(),
        ~exists(select(Invoice.id).where(Invoice.organization_id == activity.c.organization_id, Invoice.period == activity.c.period)),
        ~exists(select(AttemptBilling.id).where(
            AttemptBilling.organization_id == activity.c.organization_id, AttemptBilling.period == activity.c.period,
            AttemptBilling.state.in_(["reserved", "needs_review"]),
        )),
    ).order_by(activity.c.period, activity.c.organization_id).limit(50)).all()


def build_invoice(db: Session, organization_id: uuid.UUID, period: str) -> Invoice:
    period_bounds(period)
    reconcile_organization(db, organization_id)
    if period >= current_period():
        raise HTTPException(409, "Only closed billing months can be invoiced.")
    invoice = db.scalar(select(Invoice).where(Invoice.organization_id == organization_id, Invoice.period == period))
    if invoice:
        return invoice
    attempts = db.scalars(select(AttemptBilling).where(
        AttemptBilling.organization_id == organization_id, AttemptBilling.period == period,
    )).all()
    if any(row.state in {"reserved", "needs_review"} for row in attempts):
        raise HTTPException(409, "This period still has unsettled usage; reconcile it before invoicing.")
    lines = [
        {"session_id": str(row.session_id), "mode": row.mode, "charge_paise": row.charge_paise}
        for row in sorted(attempts, key=lambda item: item.session_id) if row.state == "settled"
    ]
    units = {}
    for receipt in usage_for_period(db, organization_id, period):
        for unit, count in receipt.quantities.items():
            units[unit] = units.get(unit, 0) + count
    invoice = Invoice(
        organization_id=organization_id, period=period, amount_paise=sum(item["charge_paise"] for item in lines),
        snapshot={
            "currency": "INR", "lines": lines, "provider_units": units,
            "credits_consumed": sum(item["mode"] == "credits" for item in lines),
            "billable_interviews": len(lines), "closed_at": now_utc().isoformat(),
            "credits": statement_credits(db, organization_id, period),
            "payg_interviews": sum(item["mode"] == "payg" for item in lines),
        },
    )
    db.add(invoice)
    db.flush()
    if settings.billing_statement_email_enabled:
        db.add(StatementEmail(invoice_id=invoice.id, due_at=now_utc()))
    return invoice
