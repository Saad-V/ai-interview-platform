import logging
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import select

from app.core.config import settings
from app.services.sarvam_pricing import PRICING_URL, published_rate

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class UsageScope:
    organization_id: uuid.UUID | None = None
    student_id: uuid.UUID | None = None
    campaign_id: uuid.UUID | None = None
    session_id: uuid.UUID | None = None
    operation: str = "inference"
    runtime_version: int | None = None


scope: ContextVar[UsageScope | None] = ContextVar("usage_scope", default=None)


@contextmanager
def track_usage(data: UsageScope):
    token = scope.set(data)
    try:
        yield
    finally:
        scope.reset(token)


def session_scope(db, interview, operation: str):
    from app.models.campaign import CampaignAttempt, Invitation

    campaign_id = None
    if interview.organization_id is not None:
        campaign_id = db.scalar(
            select(Invitation.campaign_id)
            .join(CampaignAttempt, CampaignAttempt.invitation_id == Invitation.id)
            .where(CampaignAttempt.session_id == interview.id)
        )
    return UsageScope(interview.organization_id, interview.user_id, campaign_id, interview.id, operation,
                      getattr(interview, "runtime_version", None))


def record_provider_usage(model: str, body: dict, outcome: str):
    usage = body.get("usage")
    usage = usage if isinstance(usage, dict) else {}
    prompt = usage.get("prompt_tokens")
    output = usage.get("completion_tokens")
    details = usage.get("prompt_tokens_details")
    cached = details.get("cached_tokens", 0) if isinstance(details, dict) else 0
    quantities = {}
    if type(prompt) is int and type(output) is int and min(prompt, output) >= 0:
        cached = cached if type(cached) is int and 0 <= cached <= prompt else 0
        quantities = {"input_tokens": prompt - cached, "cached_input_tokens": cached, "output_tokens": output}
        completion_details = usage.get("completion_tokens_details")
        reasoning = completion_details.get("reasoning_tokens") if isinstance(completion_details, dict) else None
        if type(reasoning) is int and 0 <= reasoning <= output:
            quantities["reasoning_tokens"] = reasoning
    for unit in ("embedding_tokens", "document_pages"):
        count = usage.get(unit)
        if type(count) is int and count >= 0:
            quantities[unit] = count
    request_id = body.get("id") if isinstance(body.get("id"), str) else None
    record_metered_usage(model, quantities, outcome, request_id)


def record_metered_usage(
    model: str, quantities: dict[str, int | float], outcome: str, request_id: str | None = None, *, confirmed: bool = True, provider: str = "sarvam",
):
    data = scope.get()
    if data is None:
        return
    from app.db.session import session_local
    from app.models.commerce import ProviderRate, ProviderUsage

    try:
        now = datetime.now(timezone.utc)
        with session_local.begin() as db:
            rates = {}
            numerator = Decimal(0)
            priced = bool(quantities) and confirmed
            for unit, count in quantities.items():
                if count == 0 or unit == "reasoning_tokens":
                    continue
                rate = db.scalar(select(ProviderRate).where(
                    ProviderRate.provider == provider, ProviderRate.model == model, ProviderRate.unit == unit,
                    ProviderRate.effective_at <= now,
                ).order_by(ProviderRate.effective_at.desc()).limit(1))
                if rate is not None:
                    price = rate.price_microrupees
                    rates[unit] = {"id": str(rate.id), "microrupees_per_million": price}
                else:
                    price = published_rate(model, unit, now, settings.sarvam_speech_pricing_plan) if provider == "sarvam" else None
                    if price is None:
                        priced = False
                        continue
                    rates[unit] = {"source": PRICING_URL, "microrupees_per_million": price}
                numerator += Decimal(str(count)) * price
            db.add(ProviderUsage(
                organization_id=data.organization_id, student_id=data.student_id, campaign_id=data.campaign_id,
                session_id=data.session_id, operation=data.operation, provider=provider, model=model,
                provider_request_id=request_id,
                outcome=outcome, quantities=quantities, rate_snapshot=rates,
                cost_nanorupees=int((numerator / 1000).to_integral_value(rounding=ROUND_HALF_UP)) if priced else None,
            ))
    except Exception:
        logger.exception("Could not persist provider usage receipt.")
        # The asynchronous reconciliation path treats absent receipts as a review case.
