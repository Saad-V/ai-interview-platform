from datetime import datetime, timedelta, timezone
from math import ceil
import secrets

from fastapi import APIRouter, Header, HTTPException, Response
from sqlalchemy import func, select

from app.api.v1.organizations import Database, PlatformAdmin
from app.core.config import settings
from app.models.commerce import AttemptBilling, Checkout, Invoice, ProviderUsage
from app.models.evaluation_job import EvaluationJob
from app.models.integrations import EmailDelivery, GoogleImport, ReportEmail, StatementEmail
from app.models.interview_event import InterviewEvent
from app.models.organization import OrganizationInvitation
from app.repositories.evaluation_job_repository import FAILED, PENDING, PROCESSING
from app.services.billing import aware

router = APIRouter(tags=["Platform operations"])


def voice_latency(db, since):
    metrics = {
        "speech.stt": {"first_partial_ms": "STT first partial", "first_final_ms": "STT first final",
                       "final_after_speech_ms": "STT speech end to final"},
        "speech.tts": {"first_audio_ms": "TTS first audio"},
        "llm.stream": {"first_token_ms": "LLM first token", "total_ms": "LLM stream total"},
        "answer.committed": {"controller_ms": "Live question selection", "answer_processing_ms": "Server answer processing",
                             "turn_to_audio_ms": "Browser submit to next audio"},
    }
    samples = {label: [] for fields in metrics.values() for label in fields.values()}
    rows = db.execute(select(InterviewEvent.kind, InterviewEvent.detail).where(
        InterviewEvent.created_at >= since, InterviewEvent.kind.in_(metrics),
    ).order_by(InterviewEvent.created_at.desc()).limit(10000))
    for kind, detail in rows:
        values = {**(detail.get("voice_metrics") or {}), **(detail.get("timings") or {})} if kind == "answer.committed" else detail
        for key, label in metrics[kind].items():
            value = values.get(key)
            if type(value) is int and 0 <= value <= 180000:
                samples[label].append(value)
    return [
        {"metric": name, "count": len(values), "p50_ms": values[ceil(len(values) * 0.5) - 1],
         "p95_ms": values[ceil(len(values) * 0.95) - 1]}
        for name, values in ((name, sorted(values)) for name, values in samples.items()) if values
    ]


def operational_metrics(db):
    now = datetime.now(timezone.utc)
    recent = now - timedelta(days=1)
    queued, oldest, processing, expired, recent_failures = db.execute(select(
        func.count().filter(EvaluationJob.status == PENDING),
        func.min(EvaluationJob.created_at).filter(EvaluationJob.status == PENDING),
        func.count().filter(EvaluationJob.status == PROCESSING),
        func.count().filter(
            EvaluationJob.status == PROCESSING,
            EvaluationJob.locked_at < now - timedelta(seconds=settings.evaluation_job_lease_seconds),
        ),
        func.count().filter(EvaluationJob.status == FAILED, EvaluationJob.completed_at >= now - timedelta(days=1)),
    ).select_from(EvaluationJob)).one()
    return {
        "evaluation_pending": queued, "evaluation_processing": processing,
        "provider_failures_24h": db.scalar(select(func.count()).select_from(ProviderUsage).where(
            ProviderUsage.created_at >= recent, ProviderUsage.outcome.in_(["error", "failed", "timeout", "empty"]),
        )),
        "email_failures_24h": sum(db.scalar(select(func.count()).select_from(model).where(
            model.updated_at >= recent, model.status.in_(["failed", "bounced", "complained", "uncertain"]),
        )) for model in (EmailDelivery, OrganizationInvitation, ReportEmail, StatementEmail)),
        "unconfirmed_checkouts": db.scalar(select(func.count()).select_from(Checkout).where(
            Checkout.status == "creating", Checkout.created_at < now - timedelta(minutes=10),
        )),
        "failed_payments_24h": db.scalar(select(func.count()).select_from(Checkout).where(
            Checkout.status == "failed", Checkout.updated_at >= recent,
        )),
        "payments_needing_review": db.scalar(select(func.count()).select_from(Checkout).where(
            Checkout.status == "payment_review",
        )),
        "unpaid_invoices": db.scalar(select(func.count()).select_from(Invoice).where(
            Invoice.paid_paise < Invoice.amount_paise,
        )),
        "oldest_pending_seconds": max(0, int((now - aware(oldest)).total_seconds())) if oldest else 0,
        "evaluation_expired_claims": expired, "evaluation_failures_24h": recent_failures,
        "receipts_needing_pricing_24h": db.scalar(select(func.count()).select_from(ProviderUsage).where(
            ProviderUsage.cost_nanorupees.is_(None), ProviderUsage.created_at >= now - timedelta(days=1),
        )),
        "attempt_billing_needs_review": db.scalar(select(func.count()).select_from(AttemptBilling).where(
            AttemptBilling.state == "needs_review",
        )),
        "uncertain_invitation_deliveries": db.scalar(select(func.count()).select_from(EmailDelivery).where(
            EmailDelivery.status == "uncertain",
        )),
        "failed_imports_24h": db.scalar(select(func.count()).select_from(GoogleImport).where(
            GoogleImport.status == "failed", GoogleImport.updated_at >= now - timedelta(days=1),
        )),
    }


@router.get("/platform/operations")
def operations(db: Database, admin: PlatformAdmin):
    return {**operational_metrics(db), "voice_latency": voice_latency(db, datetime.now(timezone.utc) - timedelta(days=1))}


@router.get("/internal/metrics", include_in_schema=False)
def prometheus_metrics(db: Database, authorization: str | None = Header(default=None)):
    token = settings.operations_metrics_token
    if not token:
        raise HTTPException(404, "Metrics are disabled.")
    if not authorization or not secrets.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
        raise HTTPException(401, "Metrics authentication required.", headers={"WWW-Authenticate": "Bearer"})
    metrics = operational_metrics(db)
    return Response(
        "".join(f"# TYPE aiin_{name} gauge\naiin_{name} {value}\n" for name, value in metrics.items()),
        media_type="text/plain; version=0.0.4", headers={"Cache-Control": "private, no-store"},
    )
