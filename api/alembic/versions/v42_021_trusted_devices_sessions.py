"""Trusted devices and revocable sessions (plan: Phase 2).

Revision ID: v42_021
Revises: v42_020
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "v42_021"
down_revision = "v42_020"
branch_labels = None
depends_on = None


def _ts(name, nullable=False, default=True):
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        nullable=nullable,
        server_default=sa.text("now()") if default else None,
    )


def upgrade():
    # Legacy 30-day JWTs (no sid) issued before this are rejected.
    op.add_column(
        "users",
        sa.Column("tokens_valid_after", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_table(
        "trusted_devices",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("device_token_hash", sa.Text(), nullable=False),
        sa.Column("label", sa.String(128), nullable=True),
        sa.Column("first_ip", postgresql.INET(), nullable=True),
        sa.Column("last_ip", postgresql.INET(), nullable=True),
        sa.Column("last_country", sa.String(2), nullable=True),
        _ts("created_at"),
        _ts("last_seen_at"),
        _ts("expires_at", default=False),
        _ts("revoked_at", nullable=True, default=False),
    )
    op.create_index("ix_trusted_devices_user_id", "trusted_devices", ["user_id"])
    op.create_index(
        "ix_trusted_devices_user_token",
        "trusted_devices",
        ["user_id", "device_token_hash"],
    )

    op.create_table(
        "user_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "trusted_device_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("trusted_devices.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("refresh_token_hash", sa.Text(), nullable=False, unique=True),
        sa.Column("family_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("ip", postgresql.INET(), nullable=True),
        sa.Column("user_agent", sa.Text(), nullable=True),
        _ts("created_at"),
        _ts("last_used_at"),
        _ts("expires_at", default=False),
        _ts("replaced_at", nullable=True, default=False),
        _ts("revoked_at", nullable=True, default=False),
    )
    op.create_index("ix_user_sessions_user_id", "user_sessions", ["user_id"])
    op.create_index("ix_user_sessions_family_id", "user_sessions", ["family_id"])
    op.create_index(
        "ix_user_sessions_trusted_device_id", "user_sessions", ["trusted_device_id"]
    )


def downgrade():
    op.drop_table("user_sessions")
    op.drop_table("trusted_devices")
    op.drop_column("users", "tokens_valid_after")
