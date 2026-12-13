"""Email verification, email sign-in codes and OAuth identities.

Revision ID: v42_017
Revises: v42_016
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "v42_017"
down_revision = "v42_016"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "users",
        sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True),
    )
    # Only passwordless (Stack) users are backfilled as verified. The old local
    # /signup never checked the email, so password users stay unverified: they
    # still log in with their password, but OAuth won't link to them by email
    # and a first email-code sign-in clears the unproven password.
    op.execute(
        "UPDATE users SET email_verified_at = COALESCE(created_at, now()) "
        "WHERE password_hash IS NULL"
    )

    op.create_table(
        "auth_otp_challenges",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        # Always stored lowercased.
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("purpose", sa.String(16), nullable=False),
        sa.Column("code_hash", sa.Text(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ip", postgresql.INET(), nullable=True),
        sa.Column("user_agent", sa.Text(), nullable=True),
        sa.Column("pending_name", sa.Text(), nullable=True),
        sa.Column("pending_password_hash", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index(
        "ix_auth_otp_challenges_email_purpose",
        "auth_otp_challenges",
        ["email", "purpose", sa.text("created_at DESC")],
    )

    op.create_table(
        "user_identities",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("provider_subject", sa.Text(), nullable=False),
        sa.Column("email", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint(
            "provider", "provider_subject", name="uq_user_identities_provider_subject"
        ),
    )


def downgrade():
    op.drop_table("user_identities")
    op.drop_index(
        "ix_auth_otp_challenges_email_purpose", table_name="auth_otp_challenges"
    )
    op.drop_table("auth_otp_challenges")
    op.drop_column("users", "email_verified_at")
