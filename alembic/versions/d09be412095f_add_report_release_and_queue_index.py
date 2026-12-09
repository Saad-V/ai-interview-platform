"""Add report release state, index leases, and repair orphaned projections."""

import sqlalchemy as sa
from alembic import op

revision = "d09be412095f"
down_revision = "ab27ce439f01"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("reports", sa.Column("organization_released_at", sa.DateTime(timezone=True)))
    op.create_index("ix_evaluation_jobs_status_locked", "evaluation_jobs", ["status", "locked_at"])
    op.create_table(
        "billing_organization_period_costs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("period", sa.String(7), nullable=False),
        sa.Column("overhead_paise", sa.BigInteger(), nullable=False),
        sa.UniqueConstraint("organization_id", "period", name="uq_billing_org_period_cost"),
        sa.CheckConstraint("overhead_paise >= 0", name="ck_billing_overhead_nonnegative"),
    )
    op.execute("""
        UPDATE reports AS report
        SET overall_score = NULL,
            report_json = report.report_json || CAST(
                '{"report_status":"FAILED","evaluation_status":"PARTIAL",
                  "summary":"Evaluation stopped before the report was ready. The transcript is available in interview history."}' AS jsonb
            )
        FROM evaluation_jobs AS job
        WHERE job.interview_session_id = report.interview_session_id
          AND job.job_type = 'FINAL_REPORT' AND job.status = 'FAILED'
          AND report.report_json->>'report_status' IN ('PENDING', 'PROCESSING')
    """)


def downgrade():
    op.drop_table("billing_organization_period_costs")
    op.drop_index("ix_evaluation_jobs_status_locked", table_name="evaluation_jobs")
    op.drop_column("reports", "organization_released_at")
