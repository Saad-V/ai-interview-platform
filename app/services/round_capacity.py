import uuid
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import select

from app.models.commerce import AttemptBilling, CreditEntry
from app.models.scheduling import RoundCapacity
from app.services.billing import aware, billing_policy, credit_lots, current_period, now_utc, payg_committed, period_bounds


def round_policy(db, organization_id):
    return billing_policy(db, organization_id)


def reserve_round(db, occurrence):
    organization_id = occurrence.organization_id
    policy = round_policy(db, organization_id)
    count = len(occurrence.participant_ids) * occurrence.settings["max_attempts"]
    common = dict(
        occurrence_id=occurrence.id, organization_id=organization_id,
        markup_bps=policy.markup_bps, fee_paise=policy.fee_paise,
    )
    if policy.mode == "credits":
        lots = credit_lots(db, organization_id, aware(occurrence.opens_at))
        if policy.credit_order == "subscription_first":
            lots.sort(key=lambda row: row[0].kind != "subscription")
        for lot, balance in lots:
            if balance <= 0 or aware(lot.expires_at) < aware(occurrence.closes_at):
                continue
            allocation = min(count, balance)
            pool_id = uuid.uuid4()
            db.add(RoundCapacity(id=pool_id, lot_id=lot.id, remaining=allocation, hold_paise=0, **common))
            db.add(CreditEntry(lot_id=lot.id, event_key=f"{pool_id}:round_hold", kind="reserve", delta=-allocation))
            count -= allocation
            if not count:
                break
        if count:
            raise HTTPException(402, f"Round {occurrence.number} needs {count} more credits valid through its deadline.")
    else:
        period = current_period(occurrence.opens_at)
        final_period = current_period(aware(occurrence.closes_at) - timedelta(microseconds=1))
        while True:
            hold = count * policy.hold_paise
            if payg_committed(db, organization_id, period) + hold > policy.monthly_limit_paise:
                raise HTTPException(402, f"Round {occurrence.number} exceeds the spending limit for {period}.")
            db.add(RoundCapacity(period=period, remaining=count, hold_paise=policy.hold_paise, **common))
            if period == final_period:
                break
            period = current_period(period_bounds(period)[1])
    db.flush()


def round_pools(db, occurrence_id):
    return db.scalars(select(RoundCapacity).where(
        RoundCapacity.occurrence_id == occurrence_id, RoundCapacity.remaining > 0,
    ).order_by(RoundCapacity.created_at, RoundCapacity.id)).all()


def release_round(db, occurrence):
    for pool in round_pools(db, occurrence.id):
        if pool.lot_id:
            db.add(CreditEntry(
                lot_id=pool.lot_id, event_key=f"{pool.id}:round_release", kind="release", delta=pool.remaining,
            ))
        pool.remaining = 0
    db.flush()


def release_round_slots(db, occurrence, remaining, event):
    for pool in round_pools(db, occurrence.id):
        if pool.lot_id:
            amount = min(remaining, pool.remaining)
            if amount:
                db.add(CreditEntry(
                    lot_id=pool.lot_id, event_key=f"{pool.id}:{event}", kind="release", delta=amount,
                ))
                pool.remaining -= amount
                remaining -= amount
        else:
            pool.remaining -= remaining


def transfer_round_attempt(db, occurrence, session_id):
    round_policy(db, occurrence.organization_id)
    cycle = current_period(now_utc())
    pools = round_pools(db, occurrence.id)
    available = next((pool for pool in pools if pool.lot_id or pool.period == cycle), None)
    if available is None:
        raise HTTPException(402, "There is no reserved interview capacity for this round.")
    available.remaining -= 1
    if not available.lot_id:
        # Each overlapping billing month holds the same unstarted slots.
        for pool in pools:
            if pool.period != cycle:
                pool.remaining -= 1
    db.add(AttemptBilling(
        organization_id=occurrence.organization_id, session_id=session_id, period=cycle,
        mode="credits" if available.lot_id else "payg", lot_id=available.lot_id,
        hold_paise=available.hold_paise, markup_bps=available.markup_bps, fee_paise=available.fee_paise,
    ))
