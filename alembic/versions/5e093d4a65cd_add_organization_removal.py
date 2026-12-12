"""Track removed organizations separately from suspended organizations."""

import sqlalchemy as sa
from alembic import op

revision = "5e093d4a65cd"
down_revision = "d09be412095f"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("organizations", sa.Column("deleted_at", sa.DateTime(timezone=True)))
    op.create_check_constraint("ck_deleted_organization_inactive", "organizations", "deleted_at IS NULL OR NOT active")


def downgrade():
    op.drop_constraint("ck_deleted_organization_inactive", "organizations", type_="check")
    op.drop_column("organizations", "deleted_at")
