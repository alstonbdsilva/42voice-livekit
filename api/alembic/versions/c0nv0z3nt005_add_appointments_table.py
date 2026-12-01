"""Add appointments table.

Revision ID: c0nv0z3nt005
Revises: c0nv0z3nt004
"""

import sqlalchemy as sa
from alembic import op

revision = "c0nv0z3nt005"
down_revision = "c0nv0z3nt004"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "appointments",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("appointment_uuid", sa.String(), nullable=True),
        sa.Column("confirmation_id", sa.String(length=32), nullable=False),
        sa.Column("caller_name", sa.String(length=255), nullable=False),
        sa.Column("caller_phone", sa.String(length=64), nullable=True),
        sa.Column("caller_email", sa.String(length=255), nullable=True),
        sa.Column("agent_name", sa.String(length=255), server_default="Voice Agent", nullable=True),
        sa.Column("title", sa.String(length=255), server_default="Appointment", nullable=True),
        sa.Column("date", sa.String(length=32), nullable=False),
        sa.Column("time", sa.String(length=32), nullable=False),
        sa.Column("duration", sa.Integer(), server_default="30", nullable=True),
        sa.Column("status", sa.String(length=32), server_default="confirmed", nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("source", sa.String(length=64), server_default="Voice Agent", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_appointments_id", "appointments", ["id"], unique=False)
    op.create_index("ix_appointments_appointment_uuid", "appointments", ["appointment_uuid"], unique=True)
    op.create_index("ix_appointments_confirmation_id", "appointments", ["confirmation_id"], unique=False)
    op.create_index("ix_appointments_date", "appointments", ["date"], unique=False)
    op.create_index("ix_appointments_status", "appointments", ["status"], unique=False)


def downgrade():
    op.drop_index("ix_appointments_status", table_name="appointments")
    op.drop_index("ix_appointments_date", table_name="appointments")
    op.drop_index("ix_appointments_confirmation_id", table_name="appointments")
    op.drop_index("ix_appointments_appointment_uuid", table_name="appointments")
    op.drop_index("ix_appointments_id", table_name="appointments")
    op.drop_table("appointments")
