import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base_model import BaseModel


class EmailDelivery(BaseModel):
    __tablename__ = "email_deliveries"
    __table_args__ = (Index("ix_email_delivery_due", "status", "due_at"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    invitation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("campaign_invitations.id"), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(120), unique=True)
    kind: Mapped[str] = mapped_column(String(20))
    encrypted_token: Mapped[str | None] = mapped_column(Text)
    invitation_revision: Mapped[int]
    status: Mapped[str] = mapped_column(String(24), default="queued")
    provider_message_id: Mapped[str | None] = mapped_column(String(120), unique=True)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(default=0)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReportEmail(BaseModel):
    __tablename__ = "report_emails"
    __table_args__ = (Index("ix_report_emails_due", "status", "due_at"),)

    report_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("reports.id", ondelete="CASCADE"), unique=True)
    status: Mapped[str] = mapped_column(String(24), default="queued")
    provider_message_id: Mapped[str | None] = mapped_column(String(120), unique=True)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(default=0)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class StatementEmail(BaseModel):
    __tablename__ = "billing_statement_emails"
    __table_args__ = (Index("ix_billing_statement_email_due", "status", "due_at"),)

    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("billing_invoices.id"), unique=True)
    status: Mapped[str] = mapped_column(String(24), default="queued")
    provider_message_id: Mapped[str | None] = mapped_column(String(120), unique=True)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(default=0)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GoogleConnection(BaseModel):
    __tablename__ = "google_connections"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"), unique=True)
    encrypted_refresh_token: Mapped[str] = mapped_column(Text)


class GoogleOAuthState(BaseModel):
    __tablename__ = "google_oauth_states"

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    state_digest: Mapped[str] = mapped_column(String(64), unique=True)
    browser_digest: Mapped[str] = mapped_column(String(64))
    encrypted_verifier: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class GoogleImport(BaseModel):
    __tablename__ = "google_imports"
    __table_args__ = (Index("ix_google_import_pending", "status", "created_at"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"), index=True)
    source_type: Mapped[str] = mapped_column(String(10))
    source_id: Mapped[str] = mapped_column(String(200))
    mapping: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), default="queued")
    cursor: Mapped[str | None] = mapped_column(Text)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(String(240))


class GoogleImportRow(BaseModel):
    __tablename__ = "google_import_rows"
    __table_args__ = (UniqueConstraint("import_id", "source_key", name="uq_google_import_row"),)

    import_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("google_imports.id"))
    source_key: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str | None] = mapped_column(String(200))
    resume_version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("resume_versions.id"))
