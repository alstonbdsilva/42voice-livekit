"""Add partner user roles and organization hierarchy columns.

Revision ID: c0nv0z3nt002
Revises: c0nv0z3nt001
"""

import sqlalchemy as sa
from alembic import op

revision = "c0nv0z3nt002"
down_revision = "c0nv0z3nt001"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "users",
        sa.Column(
            "role",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'normal_user'"),
        ),
    )
    op.add_column(
        "organizations",
        sa.Column(
            "org_type",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'partner'"),
        ),
    )
    op.add_column(
        "organizations",
        sa.Column(
            "created_by_user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


def downgrade():
    op.drop_column("organizations", "created_by_user_id")
    op.drop_column("organizations", "org_type")
    op.drop_column("users", "role")
