"""Store optional interview feedback and queue report email delivery."""

import sqlalchemy as sa
from alembic import op

revision = "a1438b9c62df"
down_revision = "8613d9ac520e"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("interview_sessions", sa.Column("experience_rating", sa.Integer()))
    op.add_column("interview_sessions", sa.Column("experience_feedback", sa.String(1000)))
    op.create_check_constraint(
        "ck_interview_experience_rating", "interview_sessions", "experience_rating BETWEEN 1 AND 5",
    )
    op.create_table(
        "report_emails",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("report_id", sa.Uuid(), sa.ForeignKey("reports.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("provider_message_id", sa.String(120), unique=True),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("claimed_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_report_emails_due", "report_emails", ["status", "due_at"])


def downgrade():
    op.drop_table("report_emails")
    op.drop_constraint("ck_interview_experience_rating", "interview_sessions", type_="check")
    op.drop_column("interview_sessions", "experience_feedback")
    op.drop_column("interview_sessions", "experience_rating")
