"""Persist live interview events, idempotent answer receipts and speech leases."""

import sqlalchemy as sa
from alembic import op

revision = "ab27ce439f01"
down_revision = "73b0f582a6ca"
branch_labels = None
depends_on = None


def columns():
    return (
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("interview_session_id", sa.Uuid(), sa.ForeignKey("interview_sessions.id", ondelete="CASCADE"), nullable=False),
    )


def upgrade():
    op.add_column("interview_sessions", sa.Column("preparation_token", sa.Uuid(), nullable=True))
    op.add_column("interview_sessions", sa.Column("preparation_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "interview_events", *columns(),
        sa.Column("runtime_version", sa.Integer(), nullable=True),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("detail", sa.JSON(), nullable=False),
    )
    op.create_index("ix_interview_events_session_created", "interview_events", ["interview_session_id", "created_at"])
    op.create_table(
        "interview_answer_submissions", *columns(),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("runtime_version", sa.Integer(), nullable=False),
        sa.Column("question_id", sa.String(128), nullable=False),
        sa.Column("answer_digest", sa.String(64), nullable=False),
        sa.Column("lease_token", sa.Uuid(), nullable=False),
        sa.Column("leased_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("response", sa.JSON(), nullable=True),
        sa.UniqueConstraint("interview_session_id", "request_id", name="uq_answer_session_request"),
        sa.UniqueConstraint("interview_session_id", "runtime_version", name="uq_answer_session_version"),
    )
    op.create_table(
        "interview_speech_leases", *columns(),
        sa.Column("channel", sa.String(8), nullable=False),
        sa.Column("owner_token", sa.Uuid(), nullable=False),
        sa.Column("runtime_version", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("starts", sa.Integer(), nullable=False),
        sa.UniqueConstraint("interview_session_id", "channel", name="uq_interview_speech_channel"),
    )


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM interview_events)
                OR EXISTS (SELECT 1 FROM interview_answer_submissions)
            THEN
                RAISE EXCEPTION 'Cannot downgrade a populated live interview schema';
            END IF;
        END $$;
    """)
    op.drop_table("interview_speech_leases")
    op.drop_table("interview_answer_submissions")
    op.drop_table("interview_events")
    op.drop_column("interview_sessions", "preparation_expires_at")
    op.drop_column("interview_sessions", "preparation_token")
