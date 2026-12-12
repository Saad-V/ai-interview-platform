import hashlib
import hmac
import uuid
from datetime import timedelta

import httpx
from fastapi import HTTPException
from sqlalchemy import func, select

from app.core.config import settings
from app.models.commerce import BillingPolicy, Checkout, CreditEntry, CreditLot, Invoice, PaymentEvent, Subscription
from app.services.billing import now_utc, organization_lock
from app.services.checkout_lifecycle import OPEN_CHECKOUT_STATUSES, checkout_status
from app.services.subscriptions import activate_term, term_for_checkout


class RazorpayGateway:
    def __init__(self):
        if not settings.razorpay_key_id or not settings.razorpay_key_secret:
            raise HTTPException(503, "Razorpay is not configured.")
        self.auth = (settings.razorpay_key_id, settings.razorpay_key_secret)

    def request(self, method, path, **kwargs):
        try:
            response = httpx.request(method, f"https://api.razorpay.com/v1/{path}", auth=self.auth, timeout=15, **kwargs)
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise HTTPException(503, "Razorpay request could not be confirmed. Reconcile the order before retrying.") from exc

    def create_order(self, checkout):
        return self.request("POST", "orders", json={
            "amount": checkout.amount_paise, "currency": "INR", "receipt": str(checkout.id),
        })

    def find_order(self, checkout):
        candidates = self.request("GET", "orders", params={"receipt": str(checkout.id)}).get("items", [])
        exact = [item for item in candidates if item.get("receipt") == str(checkout.id)]
        if len(exact) > 1:
            raise HTTPException(409, "A unique provider order could not be confirmed for this checkout.")
        return exact[0] if exact else None

    def payments(self, checkout):
        return self.request("GET", f"orders/{checkout.provider_order_id}/payments").get("items", [])

    def refunds(self, payment_id):
        page_size = 100
        for offset in range(0, 1000, page_size):
            items = self.request("GET", f"payments/{payment_id}/refunds", params={
                "count": page_size, "skip": offset,
            }).get("items", [])
            yield from items
            if len(items) < page_size:
                return
        raise HTTPException(409, "This payment has too many refunds to reconcile in one request.")


def verify_webhook(raw: bytes, signature: str):
    if not settings.razorpay_webhook_secret:
        raise HTTPException(503, "Razorpay webhooks are not configured.")
    expected = hmac.new(settings.razorpay_webhook_secret.encode(), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected):
        raise HTTPException(401, "Invalid webhook signature.")


def attach_provider_order(checkout, order):
    if order.get("receipt") != str(checkout.id) or order.get("amount") != checkout.amount_paise or order.get("currency") != "INR":
        raise HTTPException(409, "Provider order does not match this checkout.")
    order_id = order.get("id")
    if not isinstance(order_id, str) or not order_id or checkout.provider_order_id not in {None, order_id}:
        raise HTTPException(409, "Provider order ID does not match the checkout.")
    checkout.provider_order_id = order_id
    if checkout.status == "creating":
        checkout.status = "pending"


def grant_purchase(db, checkout):
    snapshot = checkout.offer_snapshot
    starts = now_utc()
    policy_id = db.scalar(select(BillingPolicy.id).where(BillingPolicy.organization_id == checkout.organization_id))
    if policy_id is None:
        db.add(BillingPolicy(organization_id=checkout.organization_id, mode="credits", monthly_limit_paise=0,
                             hold_paise=0, markup_bps=0, fee_paise=0))
    months = snapshot["months"]
    if months:
        term = activate_term(db, checkout, starts)
        starts, expires = term.starts_at, term.expires_at
    else:
        expires = starts + timedelta(days=snapshot["validity_days"])
    lot = CreditLot(
        id=uuid.uuid4(), organization_id=checkout.organization_id, checkout_id=checkout.id,
        starts_at=starts, expires_at=expires, kind="subscription" if months else "recharge",
    )
    db.add(lot)
    db.flush([lot])
    db.add(CreditEntry(lot_id=lot.id, event_key=f"{checkout.id}:grant", kind="grant", delta=snapshot["credits"]))


def apply_provider_payment(db, event_id, event_type, entity):
    provider_id = entity.get("id")
    if not isinstance(provider_id, str) or not provider_id:
        raise HTTPException(422, "Payment event has no provider object ID.")
    object_key = f"{event_type}:{provider_id}"
    if event_type == "refund.processed":
        statement = select(Checkout).where(Checkout.provider_payment_id == entity.get("payment_id"))
    else:
        order_id = entity.get("order_id")
        if not order_id:
            raise HTTPException(422, "Payment event has no order ID.")
        statement = select(Checkout).where(Checkout.provider_order_id == order_id)
    checkout = db.scalar(statement)
    if checkout is None:
        # A capture can race the order-create response. Return a retryable result.
        raise HTTPException(409, "Checkout has not been reconciled.")
    organization_lock(db, checkout.organization_id)
    db.refresh(checkout, with_for_update=True)
    existing = db.scalar(select(PaymentEvent.id).where(
        (PaymentEvent.provider_event_id == event_id) | (PaymentEvent.provider_object_id == object_key),
    ))
    if existing:
        return
    amount = entity.get("amount")
    currency = entity.get("currency")
    if event_type == "payment.failed" and currency in {"", None}:
        currency = "INR"  # Some gateway failure receipts omit the currency.
    if type(amount) is not int or amount <= 0 or currency != "INR":
        raise HTTPException(422, "Invalid payment amount or currency.")
    if event_type == "payment.captured":
        if entity.get("status") != "captured" or amount != checkout.amount_paise:
            raise HTTPException(409, "Captured payment does not match the checkout.")
        if checkout.provider_payment_id and checkout.provider_payment_id != provider_id:
            raise HTTPException(409, "A different payment already funded this checkout.")
        if checkout.provider_payment_id is None:
            checkout.provider_payment_id = provider_id
            checkout.status = "paid"
            if checkout.invoice_id:
                invoice = db.get(Invoice, checkout.invoice_id)
                if invoice.paid_paise + amount > invoice.amount_paise:
                    # A replaced checkout can still receive a late capture. Keep it for refund review.
                    checkout.status = "payment_review"
                else:
                    invoice.paid_paise += amount
            else:
                term = term_for_checkout(db, checkout)
                funded = term and term.renewed_from_id and db.scalar(select(Subscription.id).where(
                    Subscription.renewed_from_id == term.renewed_from_id, Subscription.id != term.id,
                    Subscription.starts_at.is_not(None), Subscription.cancelled_at.is_(None),
                ).limit(1))
                if funded:
                    checkout.status = "payment_review"
                else:
                    grant_purchase(db, checkout)
    elif event_type == "payment.failed":
        if entity.get("status") != "failed" or amount != checkout.amount_paise:
            raise HTTPException(409, "Failed payment does not match the checkout.")
        if checkout_status(checkout) in {"pending", "creating"}:
            checkout.status = "failed"
    elif event_type == "refund.processed":
        if entity.get("status") != "processed" or checkout.refunded_paise + amount > checkout.amount_paise:
            raise HTTPException(409, "Refund does not match the captured payment.")
        previous = checkout.refunded_paise
        needs_review = checkout.status == "payment_review"
        checkout.refunded_paise += amount
        checkout.status = "refunded" if checkout.refunded_paise == checkout.amount_paise else (
            "payment_review" if needs_review else "partially_refunded"
        )
        if not needs_review and checkout.invoice_id:
            db.get(Invoice, checkout.invoice_id).paid_paise -= amount
        elif not needs_review:
            if checkout.status == "refunded":
                term = term_for_checkout(db, checkout)
                if term:
                    term.cancelled_at = now_utc()
            credits = checkout.offer_snapshot["credits"]
            before = credits * previous // checkout.amount_paise
            after = credits * checkout.refunded_paise // checkout.amount_paise
            if after > before:
                lot = db.scalar(select(CreditLot).where(CreditLot.checkout_id == checkout.id))
                balance = db.scalar(select(func.coalesce(func.sum(CreditEntry.delta), 0)).where(CreditEntry.lot_id == lot.id))
                db.add(CreditEntry(lot_id=lot.id, event_key=f"refund:{provider_id}", kind="refund", delta=before - after))
                if balance + before - after < 0:
                    policy = db.scalar(select(BillingPolicy).where(BillingPolicy.organization_id == checkout.organization_id))
                    if policy:
                        policy.suspended = True
    db.add(PaymentEvent(
        provider_event_id=event_id, event_type=event_type, checkout_id=checkout.id,
        amount_paise=amount, provider_object_id=object_key,
    ))


def reconcile_payment(db, checkout, gateway):
    if not checkout.provider_order_id:
        # Razorpay enforces receipt uniqueness even if a previous create timed out.
        order = gateway.find_order(checkout)
        if order is None:
            if checkout_status(checkout) not in OPEN_CHECKOUT_STATUSES:
                return
            order = gateway.create_order(checkout)
        organization_lock(db, checkout.organization_id)
        db.refresh(checkout, with_for_update=True)
        attach_provider_order(checkout, order)
        db.commit()
    events = []
    paid = gateway.payments(checkout)
    for payment in paid:
        if payment.get("order_id") != checkout.provider_order_id:
            raise HTTPException(409, "A provider payment was linked to a different order.")
        if payment.get("status") in {"captured", "refunded"}:
            events.append(("payment.captured", {**payment, "status": "captured"}))
            if payment.get("amount_refunded") or payment["status"] == "refunded":
                for refund in gateway.refunds(payment["id"]):
                    if refund.get("payment_id") != payment["id"]:
                        raise HTTPException(409, "A provider refund was linked to a different payment.")
                    if refund.get("status") == "processed":
                        events.append(("refund.processed", refund))
        elif payment.get("status") == "failed":
            events.append(("payment.failed", payment))
    for event_type, entity in events:
        apply_provider_payment(db, f"reconcile:{event_type}:{entity['id']}", event_type, entity)
        db.flush()
