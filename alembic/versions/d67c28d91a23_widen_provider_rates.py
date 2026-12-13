"""Allow speech rates stored as micro-INR per million units."""

import sqlalchemy as sa
from alembic import op

revision = "d67c28d91a23"
down_revision = "b7a4e02d693c"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column("provider_rates", "price_microrupees", existing_type=sa.Integer(), type_=sa.BigInteger())


def downgrade():
    op.alter_column("provider_rates", "price_microrupees", existing_type=sa.BigInteger(), type_=sa.Integer())
