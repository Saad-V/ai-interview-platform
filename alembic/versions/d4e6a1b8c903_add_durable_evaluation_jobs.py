"""add durable asynchronous evaluation jobs

Revision ID: d4e6a1b8c903
Revises: c3f81a7d2b90
Create Date: 2026-11-18 20:30:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "d4e6a1b8c903"
down_revision: Union[str, Sequence[str], None] = "c3f81a7d2b90"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "evaluation_jobs",
        sa.Column("interview_session_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("conversation_turn_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("job_type", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="PENDING", nullable=False),
        sa.Column("idempotency_key", sa.String(length=180), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default="3", nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["conversation_turn_id"], ["conversation_turns.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["interview_session_id"], ["interview_sessions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key", name="uq_evaluation_jobs_idempotency_key"),
    )
    op.create_index("ix_evaluation_jobs_interview_session_id", "evaluation_jobs", ["interview_session_id"])
    op.create_index("ix_evaluation_jobs_conversation_turn_id", "evaluation_jobs", ["conversation_turn_id"])
    op.create_index("ix_evaluation_jobs_status_available", "evaluation_jobs", ["status", "available_at"])
    op.create_index("ix_evaluation_jobs_session_status", "evaluation_jobs", ["interview_session_id", "status"])


def downgrade() -> None:
    op.drop_index("ix_evaluation_jobs_session_status", table_name="evaluation_jobs")
    op.drop_index("ix_evaluation_jobs_status_available", table_name="evaluation_jobs")
    op.drop_index("ix_evaluation_jobs_conversation_turn_id", table_name="evaluation_jobs")
    op.drop_index("ix_evaluation_jobs_interview_session_id", table_name="evaluation_jobs")
    op.drop_table("evaluation_jobs")
