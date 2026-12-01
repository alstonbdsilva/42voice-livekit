"""Add organization_id and user_id to appointments.

Lets the dashboards show each role only its own meetings. Existing rows keep
NULL owners (visible to super admins only) because nothing recorded who they
belonged to.

Revision ID: c0nv0z3nt006
Revises: c0nv0z3nt005
"""

import sqlalchemy as sa
from alembic import op

revision = "c0nv0z3nt006"
down_revision = "c0nv0z3nt005"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "appointments",
        sa.Column("organization_id", sa.Integer(), nullable=True),
    )
    op.add_column(
        "appointments",
        sa.Column("user_id", sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        "fk_appointments_organization_id",
        "appointments",
        "organizations",
        ["organization_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_appointments_user_id",
        "appointments",
        "users",
        ["user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_appointments_organization_id", "appointments", ["organization_id"]
    )
    op.create_index("ix_appointments_user_id", "appointments", ["user_id"])


def downgrade():
    op.drop_index("ix_appointments_user_id", table_name="appointments")
    op.drop_index("ix_appointments_organization_id", table_name="appointments")
    op.drop_constraint("fk_appointments_user_id", "appointments", type_="foreignkey")
    op.drop_constraint(
        "fk_appointments_organization_id", "appointments", type_="foreignkey"
    )
    op.drop_column("appointments", "user_id")
    op.drop_column("appointments", "organization_id")
