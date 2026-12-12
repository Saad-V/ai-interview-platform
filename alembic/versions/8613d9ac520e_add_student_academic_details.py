"""Add signup names and organization-scoped academic details."""

import sqlalchemy as sa
from alembic import op

revision = "8613d9ac520e"
down_revision = "41c24e3ab9f5"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("display_name", sa.String(120)))
    op.add_column("organization_memberships", sa.Column("semester", sa.Integer()))
    op.add_column("organization_memberships", sa.Column("year_of_study", sa.Integer()))


def downgrade():
    op.drop_column("organization_memberships", "year_of_study")
    op.drop_column("organization_memberships", "semester")
    op.drop_column("users", "display_name")
