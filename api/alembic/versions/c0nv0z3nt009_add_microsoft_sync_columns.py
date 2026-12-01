"""Add Microsoft calendar sync columns on appointments.

A user can have Google and Microsoft calendars connected at the same time, so
each booking remembers one event id per provider.

Revision ID: c0nv0z3nt009
Revises: c0nv0z3nt008
"""

import sqlalchemy as sa
from alembic import op

revision = "c0nv0z3nt009"
down_revision = "c0nv0z3nt008"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "appointments", sa.Column("microsoft_event_id", sa.String(255), nullable=True)
    )
    op.add_column(
        "appointments",
        sa.Column("microsoft_sync_status", sa.String(16), nullable=True),
    )
    op.add_column(
        "appointments",
        sa.Column("microsoft_sync_error", sa.String(500), nullable=True),
    )


def downgrade():
    op.drop_column("appointments", "microsoft_sync_error")
    op.drop_column("appointments", "microsoft_sync_status")
    op.drop_column("appointments", "microsoft_event_id")
