"""Add scheduled program rounds and round-specific invitations."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "ed219f37ad49"
down_revision = "c43883a192ef"
branch_labels = None
depends_on = None


def base_columns():
    return [
        sa.Column("id", UUID(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    ]


def upgrade():
    op.create_table(
        "program_schedules", *base_columns(),
        sa.Column("organization_id", UUID(), nullable=False), sa.Column("campaign_id", UUID(), nullable=False),
        sa.Column("request_id", UUID(), nullable=False), sa.Column("rule", sa.JSON(), nullable=False),
        sa.Column("paused", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["organization_id", "campaign_id"], ["campaigns.organization_id", "campaigns.id"]),
        sa.UniqueConstraint("organization_id", "campaign_id", "id", name="uq_schedule_scope"),
        sa.UniqueConstraint("campaign_id", "request_id", name="uq_schedule_request"),
    )
    op.create_table(
        "program_occurrences", *base_columns(),
        sa.Column("organization_id", UUID(), nullable=False), sa.Column("campaign_id", UUID(), nullable=False),
        sa.Column("schedule_id", UUID(), nullable=False), sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("timezone", sa.String(80), nullable=False),
        sa.Column("release_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("opens_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closes_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reminder_at", sa.DateTime(timezone=True)), sa.Column("reminded_at", sa.DateTime(timezone=True)),
        sa.Column("fixed", sa.Boolean(), nullable=False), sa.Column("settings", sa.JSON(), nullable=False),
        sa.Column("participant_ids", sa.JSON(), nullable=False), sa.Column("status", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["organization_id", "campaign_id", "schedule_id"],
                                ["program_schedules.organization_id", "program_schedules.campaign_id", "program_schedules.id"]),
        sa.UniqueConstraint("organization_id", "campaign_id", "id", name="uq_occurrence_scope"),
        sa.UniqueConstraint("campaign_id", "number", name="uq_program_round_number"),
        sa.CheckConstraint("release_at <= opens_at AND opens_at < closes_at", name="ck_round_times"),
    )
    op.create_index("ix_program_occurrence_due", "program_occurrences", ["status", "release_at", "closes_at"])
    op.create_table(
        "round_capacity", *base_columns(),
        sa.Column("occurrence_id", UUID(), sa.ForeignKey("program_occurrences.id"), nullable=False),
        sa.Column("organization_id", UUID(), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("lot_id", UUID(), sa.ForeignKey("billing_credit_lots.id")), sa.Column("period", sa.String(7)),
        sa.Column("remaining", sa.Integer(), nullable=False), sa.Column("hold_paise", sa.Integer(), nullable=False),
        sa.Column("markup_bps", sa.Integer(), nullable=False), sa.Column("fee_paise", sa.Integer(), nullable=False),
        sa.CheckConstraint("remaining >= 0", name="ck_round_capacity_remaining"),
    )
    op.create_index("ix_round_capacity_occurrence_id", "round_capacity", ["occurrence_id"])
    op.create_index("ix_round_capacity_org_period", "round_capacity", ["organization_id", "period"])
    op.add_column("campaign_invitations", sa.Column("occurrence_id", UUID()))
    op.add_column("campaign_invitations", sa.Column("student_record_id", UUID()))
    op.add_column("campaign_invitations", sa.Column("encrypted_token", sa.Text()))
    op.alter_column("campaign_invitations", "student_id", existing_type=UUID(), nullable=True)
    op.drop_constraint("uq_invitation_campaign_student", "campaign_invitations", type_="unique")
    op.create_index("uq_legacy_invitation_student", "campaign_invitations", ["organization_id", "campaign_id", "student_id"],
                    unique=True, postgresql_where=sa.text("occurrence_id IS NULL"))
    op.create_unique_constraint("uq_round_invitation_student", "campaign_invitations", ["occurrence_id", "student_record_id"])
    op.create_foreign_key("fk_invitation_occurrence", "campaign_invitations", "program_occurrences",
                          ["organization_id", "campaign_id", "occurrence_id"], ["organization_id", "campaign_id", "id"])
    op.create_foreign_key("fk_invitation_roster", "campaign_invitations", "organization_students",
                          ["organization_id", "student_record_id"], ["organization_id", "id"])
    op.create_check_constraint("ck_invitation_owner", "campaign_invitations",
                               "(occurrence_id IS NULL AND student_id IS NOT NULL) OR "
                               "(occurrence_id IS NOT NULL AND student_record_id IS NOT NULL)")
    op.add_column("organization_invitations", sa.Column("round_invitation_id", UUID()))
    op.create_foreign_key("fk_verification_round_invitation", "organization_invitations", "campaign_invitations",
                          ["round_invitation_id"], ["id"])
    op.create_index("ix_organization_invitations_round_invitation_id", "organization_invitations", ["round_invitation_id"])


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM program_occurrences)")):
        raise RuntimeError("Scheduled round data exists. Restore a pre-migration backup to downgrade.")
    op.drop_index("ix_organization_invitations_round_invitation_id", "organization_invitations")
    op.drop_constraint("fk_verification_round_invitation", "organization_invitations", type_="foreignkey")
    op.drop_column("organization_invitations", "round_invitation_id")
    op.drop_constraint("ck_invitation_owner", "campaign_invitations", type_="check")
    op.drop_constraint("fk_invitation_roster", "campaign_invitations", type_="foreignkey")
    op.drop_constraint("fk_invitation_occurrence", "campaign_invitations", type_="foreignkey")
    op.drop_constraint("uq_round_invitation_student", "campaign_invitations", type_="unique")
    op.drop_index("uq_legacy_invitation_student", "campaign_invitations")
    op.create_unique_constraint("uq_invitation_campaign_student", "campaign_invitations", ["organization_id", "campaign_id", "student_id"])
    op.alter_column("campaign_invitations", "student_id", existing_type=UUID(), nullable=False)
    for column in ("encrypted_token", "student_record_id", "occurrence_id"):
        op.drop_column("campaign_invitations", column)
    op.drop_table("round_capacity")
    op.drop_table("program_occurrences")
    op.drop_table("program_schedules")
