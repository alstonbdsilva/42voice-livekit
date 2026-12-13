"""Default new organizations to the customer type.

Only the column default changes. Existing rows are not touched.

Revision ID: v42_015
Revises: v42_014
"""

import sqlalchemy as sa
from alembic import op

revision = "v42_015"
down_revision = "v42_014"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column(
        "organizations", "org_type", server_default=sa.text("'customer'")
    )


def downgrade():
    op.alter_column(
        "organizations", "org_type", server_default=sa.text("'partner'")
    )
