"""Add is_active to users and organizations.

Lets an admin disable an account (or a whole partner) instead of deleting it.
Existing rows stay active.

Revision ID: c0nv0z3nt007
Revises: c0nv0z3nt006
"""

import sqlalchemy as sa
from alembic import op

revision = "c0nv0z3nt007"
down_revision = "c0nv0z3nt006"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "users",
        sa.Column(
            "is_active",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
    )
    op.add_column(
        "organizations",
        sa.Column(
            "is_active",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
    )


def downgrade():
    op.drop_column("organizations", "is_active")
    op.drop_column("users", "is_active")
