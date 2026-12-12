"""Add roster-owned resume versions and reusable program cohorts."""

import sqlalchemy as sa
from alembic import op

revision = "c43883a192ef"
down_revision = "b6743ed920af"
branch_labels = None
depends_on = None


def upgrade():
    op.create_unique_constraint("uq_student_record_scope", "organization_students", ["organization_id", "id"])
    op.add_column("resume_versions", sa.Column("student_record_id", sa.Uuid()))
    op.alter_column("resume_versions", "student_id", nullable=True)
    op.create_foreign_key("fk_resume_record_scope", "resume_versions", "organization_students",
                          ["organization_id", "student_record_id"], ["organization_id", "id"])
    op.create_unique_constraint("uq_roster_resume_content", "resume_versions", ["student_record_id", "checksum"])
    op.create_check_constraint("ck_resume_has_owner", "resume_versions", "student_id IS NOT NULL OR student_record_id IS NOT NULL")
    op.execute("""
        UPDATE resume_versions AS v SET student_record_id = s.id FROM organization_students AS s
        WHERE v.organization_id = s.organization_id AND v.student_id = s.user_id
    """)
    op.add_column("campaigns", sa.Column("participant_ids", sa.JSON(), server_default="[]", nullable=False))
    op.create_table(
        "student_cohorts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("definition", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("organization_id", "name", name="uq_student_cohort_name"),
    )


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM resume_versions WHERE student_id IS NULL)")):
        raise RuntimeError("Roster-only resume versions must be retained. Roll back application code with the schema in place.")
    op.drop_table("student_cohorts")
    op.drop_column("campaigns", "participant_ids")
    op.drop_constraint("ck_resume_has_owner", "resume_versions", type_="check")
    op.drop_constraint("uq_roster_resume_content", "resume_versions", type_="unique")
    op.drop_constraint("fk_resume_record_scope", "resume_versions", type_="foreignkey")
    op.alter_column("resume_versions", "student_id", nullable=False)
    op.drop_column("resume_versions", "student_record_id")
    op.drop_constraint("uq_student_record_scope", "organization_students", type_="unique")
