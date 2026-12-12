import uuid

from fastapi import HTTPException
from sqlalchemy import or_, select

from app.models.commerce import BillingOffer, Checkout, Subscription
from app.services.billing import add_months, aware, now_utc
from app.services.checkout_lifecycle import checkout_status, open_checkout_filter


def create_term(db, checkout, *, renewed_from=None):
    term = Subscription(
        id=uuid.uuid4(), organization_id=checkout.organization_id, checkout_id=checkout.id,
        offer_id=checkout.offer_id, plan_snapshot=checkout.offer_snapshot,
        renewed_from_id=renewed_from.id if renewed_from else None,
    )
    db.add(term)
    return term


def term_for_checkout(db, checkout):
    return db.scalar(select(Subscription).where(Subscription.checkout_id == checkout.id))


def activate_term(db, checkout, now):
    term = term_for_checkout(db, checkout) or create_term(db, checkout)
    parent = db.get(Subscription, term.renewed_from_id) if term.renewed_from_id else None
    starts = max(now, aware(parent.expires_at)) if parent and not parent.cancelled_at else now
    term.starts_at, term.expires_at = starts, add_months(starts, term.plan_snapshot["months"])
    return term


def get_term(db, organization_id, term_id):
    term = db.get(Subscription, term_id)
    if term is None or term.organization_id != organization_id:
        raise HTTPException(404, "Subscription term not found.")
    return term


def successor_checkout(db, term):
    return db.scalar(select(Checkout).join(Subscription, Subscription.checkout_id == Checkout.id).where(
        Subscription.renewed_from_id == term.id, Subscription.cancelled_at.is_(None),
        or_(open_checkout_filter(now_utc()), Checkout.status.in_(["paid", "partially_refunded"])),
    ).order_by(Checkout.created_at.desc()).limit(1))


def renewal_terms(db, organization_id, term_id):
    term = get_term(db, organization_id, term_id)
    if not term.starts_at or aware(term.starts_at) > now_utc() or term.cancelled_at or term.cancel_at_term_end:
        raise HTTPException(409, "This term cannot be renewed.")
    offer = db.get(BillingOffer, term.offer_id) if term.offer_id else None
    if offer is None or not offer.active or not offer.months:
        raise HTTPException(409, "This plan is unavailable for renewal. Choose a current subscription plan.")
    return term, offer


def subscription_views(db, organization_id):
    now = now_utc()
    rows = db.execute(select(Subscription, Checkout, BillingOffer).join(
        Checkout, Checkout.id == Subscription.checkout_id,
    ).outerjoin(BillingOffer, BillingOffer.id == Subscription.offer_id).where(
        Subscription.organization_id == organization_id,
    ).order_by(Subscription.created_at.desc()).limit(100)).all()
    successors = dict(db.execute(select(Subscription.renewed_from_id, Subscription.id).join(
        Checkout, Checkout.id == Subscription.checkout_id,
    ).where(Subscription.organization_id == organization_id, Subscription.renewed_from_id.is_not(None),
            Subscription.cancelled_at.is_(None),
            or_(open_checkout_filter(now), Checkout.status.in_(["paid", "partially_refunded"])))).all())
    result = []
    for term, checkout, offer in rows:
        if term.cancelled_at:
            status = "cancelled"
        elif term.starts_at is None:
            payment = checkout_status(checkout, now)
            status = {
                "failed": "payment_failed", "expired": "checkout_expired",
                "payment_review": "payment_review", "refunded": "cancelled",
            }.get(payment, "pending_payment")
        elif aware(term.starts_at) > now:
            status = "scheduled"
        elif aware(term.expires_at) <= now:
            status = "expired"
        else:
            status = "active"
        result.append({
            "id": term.id, "checkout_id": term.checkout_id, "status": status,
            "starts_at": term.starts_at, "expires_at": term.expires_at,
            "renewal_mode": term.renewal_mode, "cancel_at_term_end": term.cancel_at_term_end,
            "renewed_from_id": term.renewed_from_id, "renewal_id": successors.get(term.id),
            "can_renew": bool(status in {"active", "expired"} and not term.cancel_at_term_end
                              and term.id not in successors and offer and offer.active and offer.months),
            "renewal_price_paise": offer.price_paise if offer and offer.active else None,
            "plan": {key: term.plan_snapshot.get(key) for key in ("name", "months", "credits", "price_paise")},
        })
    return result
