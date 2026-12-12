"""Add account types and renewable student join codes."""

import sqlalchemy as sa
from alembic import op

revision = "41c24e3ab9f5"
down_revision = "5e093d4a65cd"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("account_type", sa.String(20), nullable=False, server_default="legacy"))
    op.create_check_constraint("ck_user_account_type", "users", "account_type IN ('legacy', 'student', 'organization')")
    op.add_column("organizations", sa.Column("student_join_code_digest", sa.String(64)))
    op.add_column("organizations", sa.Column("student_join_code_expires_at", sa.DateTime(timezone=True)))
    op.create_unique_constraint("uq_organization_student_join_code", "organizations", ["student_join_code_digest"])


def downgrade():
    op.drop_constraint("uq_organization_student_join_code", "organizations", type_="unique")
    op.drop_column("organizations", "student_join_code_expires_at")
    op.drop_column("organizations", "student_join_code_digest")
    op.drop_constraint("ck_user_account_type", "users", type_="check")
    op.drop_column("users", "account_type")
