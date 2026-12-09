from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.ai.llm import close_provider, validate_provider_configuration
from app.ai.providers.errors import LLMProviderError
from app.core.config import settings

from app.api.v1.interview_sessions import router as interview_router
from app.api.v1.resumes import router as resume_router
from app.api.v1.job_descriptions import router as job_description_router
from app.api.v1.auth import router as auth_router
from app.api.v1.organizations import router as organization_router
from app.api.v1.documents import router as document_router
from app.api.v1.campaigns import router as campaign_router
from app.api.v1.billing import router as billing_router
from app.api.v1.integrations import router as integrations_router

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
    expose_headers=["Content-Disposition"],
)


@app.get("/")
def root():
    return {"message": "Hello World"}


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
app.include_router(document_router, prefix="/api/v1")
app.include_router(campaign_router, prefix="/api/v1")
app.include_router(billing_router, prefix="/api/v1")
app.include_router(integrations_router, prefix="/api/v1")
