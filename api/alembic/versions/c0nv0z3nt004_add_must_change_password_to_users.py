"""Add must_change_password column to users table.

Revision ID: c0nv0z3nt004
Revises: c0nv0z3nt003
"""

import sqlalchemy as sa
from alembic import op

revision = "c0nv0z3nt004"
down_revision = "c0nv0z3nt003"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "users",
        sa.Column(
            "must_change_password",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )


def downgrade():
    op.drop_column("users", "must_change_password")
