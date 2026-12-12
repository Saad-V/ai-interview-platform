"""Introduce independent student records and verified onboarding invitations."""

import sqlalchemy as sa
from alembic import op

revision = "b6743ed920af"
down_revision = "a1438b9c62df"
branch_labels = None
depends_on = None


def timestamps():
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    ]


def upgrade():
    op.add_column("organizations", sa.Column("website", sa.String(500)))
    op.add_column("organizations", sa.Column("institution_details", sa.String(2000)))
    op.create_table(
        "organization_students",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("display_name", sa.String(120)),
        sa.Column("student_number", sa.String(80)),
        sa.Column("department", sa.String(120)),
        sa.Column("semester", sa.Integer()),
        sa.Column("year_of_study", sa.Integer()),
        sa.Column("graduation_year", sa.Integer()),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("source", sa.String(20), nullable=False),
        *timestamps(),
        sa.UniqueConstraint("organization_id", "email", name="uq_roster_email"),
        sa.UniqueConstraint("organization_id", "student_number", name="uq_roster_student_number"),
        sa.UniqueConstraint("organization_id", "user_id", name="uq_roster_user"),
    )
    op.execute("""
        INSERT INTO organization_students (
            id, organization_id, user_id, email, display_name, student_number, department,
            semester, year_of_study, active, source, created_at, updated_at
        )
        SELECT m.id, m.organization_id, m.user_id, u.email, COALESCE(m.display_name, u.display_name),
            m.student_number, m.department, m.semester, m.year_of_study, m.active, 'legacy', m.created_at, m.updated_at
        FROM organization_memberships AS m JOIN users AS u ON u.id = m.user_id
        WHERE m.role = 'student'
    """)
    op.create_table(
        "organization_invitations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id")),
        sa.Column("invited_by", sa.Uuid(), sa.ForeignKey("users.id")),
        sa.Column("student_record_id", sa.Uuid(), sa.ForeignKey("organization_students.id")),
        sa.Column("campaign_id", sa.Uuid(), sa.ForeignKey("campaigns.id")),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("role", sa.String(20), nullable=False),
        sa.Column("registration", sa.JSON()),
        sa.Column("token_digest", sa.String(64), nullable=False, unique=True),
        sa.Column("encrypted_token", sa.Text()),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("provider_message_id", sa.String(120), unique=True),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("claimed_at", sa.DateTime(timezone=True)),
        sa.Column("attempts", sa.Integer(), nullable=False),
        *timestamps(),
    )
    op.create_index("ix_organization_invitation_due", "organization_invitations", ["status", "due_at"])
    op.create_index("ix_organization_invitations_organization_id", "organization_invitations", ["organization_id"])
    op.create_index("ix_organization_invitations_email", "organization_invitations", ["email"])
    op.create_index(
        "uq_organization_pending_owner_email", "organization_invitations", ["email"], unique=True,
        postgresql_where=sa.text("role = 'owner' AND accepted_at IS NULL"),
    )


def downgrade():
    op.drop_table("organization_invitations")
    op.drop_table("organization_students")
    op.drop_column("organizations", "institution_details")
    op.drop_column("organizations", "website")
