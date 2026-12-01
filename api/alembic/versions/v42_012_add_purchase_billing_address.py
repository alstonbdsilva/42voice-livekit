"""Keep the buyer's billing address for the invoice.

Revision ID: v42_012
Revises: v42_011
"""

import sqlalchemy as sa
from alembic import op

revision = "v42_012"
down_revision = "v42_011"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("plan_purchases", sa.Column("customer_address", sa.Text))


def downgrade():
    op.drop_column("plan_purchases", "customer_address")
