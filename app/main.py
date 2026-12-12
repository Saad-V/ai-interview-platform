from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.ai.llm import close_provider, validate_provider_configuration
from app.ai.providers.errors import LLMProviderError
from app.core.config import settings

from app.api.v1.interview_sessions import router as interview_router
from app.api.v1.resumes import router as resume_router
from app.api.v1.job_descriptions import router as job_description_router
from app.api.v1.auth import router as auth_router
from app.api.v1.organizations import router as organization_router
from app.api.v1.organization_team import router as organization_team_router
from app.api.v1.roster_imports import router as roster_import_router
from app.api.v1.documents import router as document_router
from app.api.v1.campaigns import router as campaign_router
from app.api.v1.program_planning import router as program_planning_router
from app.api.v1.program_rounds import router as program_rounds_router
from app.api.v1.billing import router as billing_router
from app.api.v1.integrations import router as integrations_router
from app.api.v1.interview_voice import router as voice_router
from app.api.v1.outcomes import router as outcomes_router
from app.api.v1.operations import router as operations_router
from app.db.session import session_local
from app.models.report import Report
from app.models.campaign import Cohort, Invitation, ResumeVersion
from app.models.organization import Organization, OrganizationInvitation, OrganizationMembership, OrganizationStudent
from app.models.scheduling import ProgramOccurrence, RoundCapacity
from app.models.commerce import Subscription
from app.models.integrations import StatementEmail
from app.models.user import User

from fastapi.middleware.cors import CORSMiddleware
import logging

logger = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(_app: FastAPI):
    validate_provider_configuration()
    try:
        yield
    finally:
        close_provider()


app = FastAPI(lifespan=lifespan)


@app.exception_handler(LLMProviderError)
async def handle_llm_provider_error(
    _request: Request,
    exc: LLMProviderError,
) -> JSONResponse:
    # Provider exception strings are kept in server logs; only a safe message
    # is returned to the client.
    logger.error(
        "LLM provider failure: %s: %s",
        type(exc).__name__,
        str(exc),
        exc_info=(type(exc), exc, exc.__traceback__),
    )
    return JSONResponse(
        status_code=exc.http_status,
        content={"detail": exc.public_message},
    )


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.parsed_cors_allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition", "X-Audio-Sample-Rate"],
)


@app.get("/")
def root():
    return {"service": "AiiN API"}


@app.get("/health/live")
def liveness():
    return {"status": "live"}


@app.get("/health/ready")
def readiness():
    try:
        with session_local() as db:
            db.execute(select(Report.organization_released_at).limit(0))
            db.execute(select(Organization.deleted_at, Organization.student_join_code_digest).limit(0))
            db.execute(select(User.account_type, User.display_name).limit(0))
            db.execute(select(OrganizationMembership.semester, OrganizationMembership.year_of_study).limit(0))
            db.execute(select(OrganizationStudent.id).limit(0))
            db.execute(select(OrganizationInvitation.round_invitation_id).limit(0))
            db.execute(select(Cohort.id).limit(0))
            db.execute(select(ResumeVersion.student_record_id).limit(0))
            db.execute(select(Invitation.occurrence_id).limit(0))
            db.execute(select(ProgramOccurrence.id).limit(0))
            db.execute(select(RoundCapacity.id).limit(0))
            db.execute(select(Subscription.id).limit(0))
            db.execute(select(StatementEmail.id).limit(0))
    except SQLAlchemyError:
        logger.warning("Database or report schema is unavailable.")
        return JSONResponse(status_code=503, content={"status": "unavailable"})
    return {"status": "ready"}


app.include_router(
    interview_router,
    prefix="/api/v1",
)

app.include_router(
    resume_router,
    prefix="/api/v1",
)

app.include_router(
    job_description_router,
    prefix="/api/v1",
)

app.include_router(
    auth_router,
    prefix="/api/v1",
)
app.include_router(organization_router, prefix="/api/v1")
app.include_router(organization_team_router, prefix="/api/v1")
app.include_router(roster_import_router, prefix="/api/v1")
app.include_router(document_router, prefix="/api/v1")
app.include_router(campaign_router, prefix="/api/v1")
app.include_router(program_planning_router, prefix="/api/v1")
app.include_router(program_rounds_router, prefix="/api/v1")
app.include_router(billing_router, prefix="/api/v1")
app.include_router(integrations_router, prefix="/api/v1")
app.include_router(voice_router, prefix="/api/v1")
app.include_router(outcomes_router, prefix="/api/v1")
app.include_router(operations_router, prefix="/api/v1")
