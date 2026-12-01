"""Add calendar_connections and Google sync columns on appointments.

Revision ID: c0nv0z3nt008
Revises: c0nv0z3nt007
"""

import sqlalchemy as sa
from alembic import op

revision = "c0nv0z3nt008"
down_revision = "c0nv0z3nt007"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "calendar_connections",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "organization_id",
            sa.Integer(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("provider", sa.String(32), nullable=False, server_default="google"),
        sa.Column("account_email", sa.String(255), nullable=True),
        sa.Column("access_token_enc", sa.Text(), nullable=True),
        sa.Column("refresh_token_enc", sa.Text(), nullable=True),
        sa.Column("token_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("calendar_id", sa.String(255), nullable=False, server_default="primary"),
        sa.Column("calendar_name", sa.String(255), nullable=True),
        sa.Column("time_zone", sa.String(64), nullable=True),
        sa.Column("status", sa.String(32), nullable=False, server_default="active"),
        sa.Column("last_error", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("user_id", "provider", name="uq_calendar_connection_user"),
    )
    op.create_index(
        "ix_calendar_connections_user_id", "calendar_connections", ["user_id"]
    )
    op.create_index("ix_calendar_connections_id", "calendar_connections", ["id"])

    op.add_column(
        "appointments", sa.Column("google_event_id", sa.String(255), nullable=True)
    )
    op.add_column(
        "appointments", sa.Column("google_sync_status", sa.String(16), nullable=True)
    )
    op.add_column(
        "appointments", sa.Column("google_sync_error", sa.String(500), nullable=True)
    )


def downgrade():
    op.drop_column("appointments", "google_sync_error")
    op.drop_column("appointments", "google_sync_status")
    op.drop_column("appointments", "google_event_id")
    op.drop_index("ix_calendar_connections_id", table_name="calendar_connections")
    op.drop_index("ix_calendar_connections_user_id", table_name="calendar_connections")
    op.drop_table("calendar_connections")
