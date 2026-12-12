from datetime import timedelta

from sqlalchemy import and_, update

from app.models.commerce import Checkout
from app.services.billing import aware, now_utc


CHECKOUT_LIFETIME = timedelta(minutes=15)
OPEN_CHECKOUT_STATUSES = ("creating", "pending", "failed")


def checkout_deadline(row):
    return aware(row.created_at) + CHECKOUT_LIFETIME


def checkout_status(row, now=None):
    if row.status in OPEN_CHECKOUT_STATUSES and checkout_deadline(row) <= (now or now_utc()):
        return "expired"
    return row.status


def open_checkout_filter(now):
    return and_(Checkout.status.in_(OPEN_CHECKOUT_STATUSES), Checkout.created_at > now - CHECKOUT_LIFETIME)


def expire_due_checkouts(db, now):
    return db.execute(update(Checkout).where(
        Checkout.status.in_(OPEN_CHECKOUT_STATUSES), Checkout.created_at <= now - CHECKOUT_LIFETIME,
    ).values(status="expired")).rowcount
