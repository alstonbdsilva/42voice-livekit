"""Platform developer role (above super admin).

Revision ID: v42_022
Revises: v42_021
"""

import sqlalchemy as sa
from alembic import op

revision = "v42_022"
down_revision = "v42_021"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "users",
        sa.Column(
            "is_developer",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    # A developer is always a super admin too, so every existing "is this a
    # superuser" check (cannot be edited, disabled, deleted, impersonated via
    # OAuth/OTP...) covers developers without having to be repeated.
    op.create_check_constraint(
        "ck_users_developer_is_superuser",
        "users",
        "NOT is_developer OR is_superuser IS TRUE",
    )


def downgrade():
    op.drop_constraint("ck_users_developer_is_superuser", "users", type_="check")
    op.drop_column("users", "is_developer")
