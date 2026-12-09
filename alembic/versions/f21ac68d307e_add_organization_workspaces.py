"""Add organization workspaces, scoped interviews and audited resume access."""

import sqlalchemy as sa
from alembic import op

revision = "f21ac68d307e"
down_revision = "d4e6a1b8c903"
branch_labels = None
depends_on = None


def record_columns():
    return (
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def upgrade():
    op.create_table(
        "organizations", *record_columns(),
        sa.Column("slug", sa.String(80), nullable=False, unique=True),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("practice_enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.CheckConstraint("kind IN ('academic', 'company', 'training')", name="ck_organization_kind"),
    )
    op.create_table(
        "organization_memberships", *record_columns(),
        sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("role", sa.String(20), nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("student_number", sa.String(80)),
        sa.Column("department", sa.String(120)),
        sa.Column("display_name", sa.String(120)),
        sa.Column("skills", sa.String(1000)),
        sa.Column("professional_url", sa.String(500)),
        sa.Column("education", sa.String(1200)),
        sa.Column("experience", sa.String(2000)),
        sa.UniqueConstraint("organization_id", "user_id", name="uq_organization_member_user"),
        sa.UniqueConstraint("organization_id", "student_number", name="uq_organization_student_number"),
        sa.CheckConstraint(
            "role IN ('owner', 'administrator', 'coordinator', 'interviewer', 'viewer', 'student')",
            name="ck_organization_member_role",
        ),
    )
    op.create_index("ix_organization_memberships_user_id", "organization_memberships", ["user_id"])
    op.create_table(
        "platform_administrators", *record_columns(),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False, unique=True),
    )
    op.create_table(
        "organization_audit_events", *record_columns(),
        sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("actor_user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("action", sa.String(80), nullable=False),
        sa.Column("resource_id", sa.Uuid(), nullable=False),
    )
    op.create_index("ix_organization_audit_events_org_created", "organization_audit_events", ["organization_id", "created_at"])
    op.create_table(
        "resume_support_grants", *record_columns(),
        sa.Column("resume_id", sa.Uuid(), sa.ForeignKey("resumes.id"), nullable=False),
        sa.Column("administrator_user_id", sa.Uuid(), sa.ForeignKey("platform_administrators.user_id"), nullable=False),
        sa.Column("approved_by_user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("purpose", sa.String(240), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "ix_resume_support_grants_lookup", "resume_support_grants",
        ["resume_id", "administrator_user_id", "expires_at"],
    )
    op.add_column("interview_sessions", sa.Column("organization_id", sa.Uuid(), nullable=True))
    op.create_check_constraint(
        "ck_interview_tenant_has_user", "interview_sessions", "organization_id IS NULL OR user_id IS NOT NULL",
    )
    op.create_foreign_key(
        "fk_interview_organization_member", "interview_sessions", "organization_memberships",
        ["organization_id", "user_id"], ["organization_id", "user_id"],
    )
    op.create_index("ix_interview_sessions_organization_user", "interview_sessions", ["organization_id", "user_id"])


def downgrade():
    # Returning these attempts to personal scope could restore access to revoked members.
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM interview_sessions WHERE organization_id IS NOT NULL)
                OR EXISTS (SELECT 1 FROM organizations)
                OR EXISTS (SELECT 1 FROM platform_administrators)
            THEN
                RAISE EXCEPTION 'Cannot downgrade a populated organization workspace schema';
            END IF;
        END $$;
    """)
    op.drop_index("ix_interview_sessions_organization_user", table_name="interview_sessions")
    op.drop_constraint("fk_interview_organization_member", "interview_sessions", type_="foreignkey")
    op.drop_constraint("ck_interview_tenant_has_user", "interview_sessions", type_="check")
    op.drop_column("interview_sessions", "organization_id")
    op.drop_table("resume_support_grants")
    op.drop_table("organization_audit_events")
    op.drop_table("platform_administrators")
    op.drop_table("organization_memberships")
    op.drop_table("organizations")
