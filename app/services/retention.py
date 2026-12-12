from datetime import timedelta

from sqlalchemy import delete, select, update

from app.core.config import settings
from app.models.campaign import Invitation
from app.models.interview_event import InterviewEvent, InterviewSpeechLease
from app.models.organization import OrganizationInvitation
from app.services.billing import now_utc


def prune_operational_metadata(db):
    now = now_utc()
    cutoff = now - timedelta(days=settings.operational_metadata_retention_days)
    old_events = select(InterviewEvent.id).where(InterviewEvent.created_at < cutoff).order_by(
        InterviewEvent.created_at,
    ).limit(1000)
    events = db.execute(delete(InterviewEvent).where(InterviewEvent.id.in_(old_events))).rowcount
    old_leases = select(InterviewSpeechLease.id).where(InterviewSpeechLease.expires_at < cutoff).limit(1000)
    leases = db.execute(delete(InterviewSpeechLease).where(InterviewSpeechLease.id.in_(old_leases))).rowcount
    secrets = 0
    for model in (OrganizationInvitation, Invitation):
        expired = select(model.id).where(model.expires_at <= now, model.encrypted_token.is_not(None)).limit(1000)
        secrets += db.execute(update(model).where(model.id.in_(expired), model.expires_at <= now)
                              .values(encrypted_token=None)).rowcount
    return {"events": events, "leases": leases, "expired_links_redacted": secrets}
