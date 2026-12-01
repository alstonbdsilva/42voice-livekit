"""Add name, first_name, and last_name columns to users table.

Revision ID: c0nv0z3nt003
Revises: c0nv0z3nt002
"""

import sqlalchemy as sa
from alembic import op

revision = "c0nv0z3nt003"
down_revision = "c0nv0z3nt002"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "users",
        sa.Column(
            "name",
            sa.String(length=255),
            nullable=True,
        ),
    )
    op.add_column(
        "users",
        sa.Column(
            "first_name",
            sa.String(length=255),
            nullable=True,
        ),
    )
    op.add_column(
        "users",
        sa.Column(
            "last_name",
            sa.String(length=255),
            nullable=True,
        ),
    )


def downgrade():
    op.drop_column("users", "last_name")
    op.drop_column("users", "first_name")
    op.drop_column("users", "name")
