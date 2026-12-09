from datetime import datetime, timedelta, timezone

from fastapi import APIRouter
from sqlalchemy import func, select

from app.api.v1.organizations import Database, PlatformAdmin
from app.core.config import settings
from app.models.commerce import AttemptBilling, ProviderUsage
from app.models.evaluation_job import EvaluationJob
from app.models.integrations import EmailDelivery, GoogleImport
from app.repositories.evaluation_job_repository import FAILED, PENDING, PROCESSING
from app.services.billing import aware

router = APIRouter(tags=["Platform operations"])


@router.get("/platform/operations")
def operations(db: Database, admin: PlatformAdmin):
    now = datetime.now(timezone.utc)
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
