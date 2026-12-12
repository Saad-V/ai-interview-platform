"""Track prepaid terms while preserving existing checkouts and credit lots."""

from alembic import op
import sqlalchemy as sa

revision = "b7a4e02d693c"
down_revision = "ed219f37ad49"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index("ix_interview_events_created_at", "interview_events", ["created_at"])
    op.add_column("billing_policies", sa.Column("overdue_grace_days", sa.Integer()))
    op.add_column("billing_checkouts", sa.Column("reconcile_after", sa.DateTime(timezone=True)))
    op.create_table(
        "billing_subscriptions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("checkout_id", sa.Uuid(), sa.ForeignKey("billing_checkouts.id"), nullable=False, unique=True),
        sa.Column("offer_id", sa.Uuid(), sa.ForeignKey("billing_offers.id")),
        sa.Column("renewed_from_id", sa.Uuid(), sa.ForeignKey("billing_subscriptions.id")),
        sa.Column("plan_snapshot", sa.JSON(), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True)),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("cancelled_at", sa.DateTime(timezone=True)),
        sa.Column("cancel_at_term_end", sa.Boolean(), nullable=False),
        sa.Column("renewal_mode", sa.String(16), nullable=False),
        sa.CheckConstraint("renewal_mode = 'manual'", name="ck_subscription_renewal_mode"),
    )
    op.create_index("ix_billing_subscription_org_start", "billing_subscriptions", ["organization_id", "starts_at"])
    op.create_table(
        "billing_statement_emails",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("invoice_id", sa.Uuid(), sa.ForeignKey("billing_invoices.id"), nullable=False, unique=True),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("provider_message_id", sa.String(120), unique=True),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("claimed_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_billing_statement_email_due", "billing_statement_emails", ["status", "due_at"])
    # Reuse checkout UUIDs for historical subscriptions. The IDs are unique in their own table.
    op.execute("""
        INSERT INTO billing_subscriptions
            (id, organization_id, checkout_id, offer_id, plan_snapshot, created_at, updated_at,
             starts_at, expires_at, cancelled_at, cancel_at_term_end, renewal_mode)
        SELECT c.id, c.organization_id, c.id, c.offer_id, c.offer_snapshot, c.created_at, c.updated_at,
               l.starts_at, l.expires_at, CASE WHEN c.status = 'refunded' THEN c.updated_at END, false, 'manual'
        FROM billing_checkouts c LEFT JOIN billing_credit_lots l ON l.checkout_id = c.id
        WHERE c.offer_snapshot->>'months' IN ('1', '6', '12')
    """)


def downgrade():
    if op.get_bind().scalar(sa.text("""
        SELECT EXISTS (
            SELECT 1 FROM billing_subscriptions WHERE renewed_from_id IS NOT NULL OR cancel_at_term_end
        ) OR EXISTS (SELECT 1 FROM billing_statement_emails)
    """)):
        raise RuntimeError("Phase 5 billing history exists. Retain the schema when rolling back the application.")
    op.drop_table("billing_statement_emails")
    op.drop_table("billing_subscriptions")
    op.drop_column("billing_checkouts", "reconcile_after")
    op.drop_column("billing_policies", "overdue_grace_days")
    op.drop_index("ix_interview_events_created_at", table_name="interview_events")
