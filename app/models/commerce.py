import uuid
from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base_model import BaseModel


class BillingOffer(BaseModel):
    __tablename__ = "billing_offers"
    __table_args__ = (
        CheckConstraint("months IN (0, 1, 6, 12)", name="ck_offer_months"),
        CheckConstraint("credits > 0 AND price_paise > 0 AND validity_days > 0", name="ck_offer_positive"),
    )

    name: Mapped[str] = mapped_column(String(120))
    months: Mapped[int]
    credits: Mapped[int]
    price_paise: Mapped[int]
    validity_days: Mapped[int]
    active: Mapped[bool] = mapped_column(default=True)


class BillingPolicy(BaseModel):
    __tablename__ = "billing_policies"
    __table_args__ = (CheckConstraint("mode IN ('credits', 'payg')", name="ck_billing_mode"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"), unique=True)
    mode: Mapped[str] = mapped_column(String(12))
    monthly_limit_paise: Mapped[int]
    hold_paise: Mapped[int]
    markup_bps: Mapped[int]
    fee_paise: Mapped[int]
    credit_order: Mapped[str] = mapped_column(String(20), default="subscription_first")
    suspended: Mapped[bool] = mapped_column(default=False)
    overdue_grace_days: Mapped[int | None]


class ProviderRate(BaseModel):
    __tablename__ = "provider_rates"
    __table_args__ = (UniqueConstraint("provider", "model", "unit", "effective_at", name="uq_provider_rate_effective"),)

    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(100))
    unit: Mapped[str] = mapped_column(String(40))
    # INR micro-units per million provider units.
    price_microrupees: Mapped[int] = mapped_column(BigInteger)
    effective_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Checkout(BaseModel):
    __tablename__ = "billing_checkouts"
    __table_args__ = (UniqueConstraint("organization_id", "request_id", name="uq_checkout_request"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"), index=True)
    offer_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("billing_offers.id"))
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("billing_invoices.id"))
    request_id: Mapped[uuid.UUID]
    amount_paise: Mapped[int]
    offer_snapshot: Mapped[dict] = mapped_column(JSON)
    provider_order_id: Mapped[str | None] = mapped_column(String(120), unique=True)
    provider_payment_id: Mapped[str | None] = mapped_column(String(120), unique=True)
    status: Mapped[str] = mapped_column(String(24), default="creating")
    refunded_paise: Mapped[int] = mapped_column(default=0)
    reconcile_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Subscription(BaseModel):
    __tablename__ = "billing_subscriptions"
    __table_args__ = (
        Index("ix_billing_subscription_org_start", "organization_id", "starts_at"),
        CheckConstraint("renewal_mode = 'manual'", name="ck_subscription_renewal_mode"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    checkout_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("billing_checkouts.id"), unique=True)
    offer_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("billing_offers.id"))
    renewed_from_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("billing_subscriptions.id"))
    plan_snapshot: Mapped[dict] = mapped_column(JSON)
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_at_term_end: Mapped[bool] = mapped_column(default=False)
    renewal_mode: Mapped[str] = mapped_column(String(16), default="manual")


class CreditLot(BaseModel):
    __tablename__ = "billing_credit_lots"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"), index=True)
    checkout_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("billing_checkouts.id"), unique=True)
    kind: Mapped[str] = mapped_column(String(16))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CreditEntry(BaseModel):
    __tablename__ = "billing_credit_entries"

    lot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("billing_credit_lots.id"), index=True)
    session_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("interview_sessions.id"))
    event_key: Mapped[str] = mapped_column(String(160), unique=True)
    kind: Mapped[str] = mapped_column(String(16))
    delta: Mapped[int]


class AttemptBilling(BaseModel):
    __tablename__ = "billing_attempts"
    __table_args__ = (Index("ix_billing_attempt_org_month", "organization_id", "period"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("interview_sessions.id"), unique=True)
    lot_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("billing_credit_lots.id"))
    period: Mapped[str] = mapped_column(String(7))
    state: Mapped[str] = mapped_column(String(16), default="reserved")
    mode: Mapped[str] = mapped_column(String(12))
    hold_paise: Mapped[int]
    markup_bps: Mapped[int]
    fee_paise: Mapped[int]
    charge_paise: Mapped[int] = mapped_column(default=0)


class ProviderUsage(BaseModel):
    __tablename__ = "provider_usage"
    __table_args__ = (Index("ix_usage_org_created", "organization_id", "created_at"),)

    organization_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("organizations.id"))
    session_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("interview_sessions.id"), index=True)
    student_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    campaign_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("campaigns.id"))
    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(100))
    operation: Mapped[str] = mapped_column(String(40))
    provider_request_id: Mapped[str | None] = mapped_column(String(150))
    outcome: Mapped[str] = mapped_column(String(32))
    quantities: Mapped[dict] = mapped_column(JSON)
    rate_snapshot: Mapped[dict] = mapped_column(JSON)
    # Nano-rupees retain precision on small individual requests.
    cost_nanorupees: Mapped[int | None] = mapped_column(BigInteger)


class Invoice(BaseModel):
    __tablename__ = "billing_invoices"
    __table_args__ = (UniqueConstraint("organization_id", "period", name="uq_invoice_org_period"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    period: Mapped[str] = mapped_column(String(7))
    amount_paise: Mapped[int]
    paid_paise: Mapped[int] = mapped_column(default=0)
    snapshot: Mapped[dict] = mapped_column(JSON)


class OrganizationPeriodCost(BaseModel):
    __tablename__ = "billing_organization_period_costs"
    __table_args__ = (
        UniqueConstraint("organization_id", "period", name="uq_billing_org_period_cost"),
        CheckConstraint("overhead_paise >= 0", name="ck_billing_overhead_nonnegative"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    period: Mapped[str] = mapped_column(String(7))
    overhead_paise: Mapped[int] = mapped_column(BigInteger)


class PaymentEvent(BaseModel):
    __tablename__ = "billing_payment_events"

    provider_event_id: Mapped[str] = mapped_column(String(180), unique=True)
    event_type: Mapped[str] = mapped_column(String(40))
    checkout_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("billing_checkouts.id"))
    amount_paise: Mapped[int]
    provider_object_id: Mapped[str] = mapped_column(String(120), unique=True)
