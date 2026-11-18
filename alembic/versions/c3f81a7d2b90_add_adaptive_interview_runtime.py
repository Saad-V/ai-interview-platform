"""add persistent adaptive interview runtime state and qualitative reports

Revision ID: c3f81a7d2b90
Revises: 9d2f4a6b8c10
Create Date: 2026-11-18 17:30:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "c3f81a7d2b90"
down_revision: Union[str, Sequence[str], None] = "9d2f4a6b8c10"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "interview_sessions",
        sa.Column("runtime_state_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "interview_sessions",
        sa.Column("runtime_version", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.alter_column(
        "reports",
        "overall_score",
        existing_type=sa.Float(),
        nullable=True,
    )


def downgrade() -> None:
    op.execute("UPDATE reports SET overall_score = 0 WHERE overall_score IS NULL")
    op.alter_column(
        "reports",
        "overall_score",
        existing_type=sa.Float(),
        nullable=False,
    )
    op.drop_column("interview_sessions", "runtime_version")
    op.drop_column("interview_sessions", "runtime_state_json")
