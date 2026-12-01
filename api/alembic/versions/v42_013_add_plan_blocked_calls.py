"""Remember calls that were refused for lack of a plan, to notify people.

Revision ID: v42_013
Revises: v42_012
"""

import sqlalchemy as sa
from alembic import op

revision = "v42_013"
down_revision = "v42_012"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "plan_blocked_calls",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "organization_id",
            sa.Integer,
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        # Owner of the agent, so a client only sees their own agents' calls.
        sa.Column("agent_owner_id", sa.Integer),
        sa.Column("workflow_id", sa.Integer),
        sa.Column("workflow_name", sa.String(255)),
        sa.Column("channel", sa.String(16), nullable=False),
        sa.Column("phone_number", sa.String(64)),
        sa.Column("reason", sa.String(255), nullable=False),
        sa.Column("count", sa.Integer, nullable=False, server_default=sa.text("1")),
        sa.Column("last_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_plan_blocked_calls_id", "plan_blocked_calls", ["id"])
    op.create_index(
        "ix_plan_blocked_calls_org_last",
        "plan_blocked_calls",
        ["organization_id", "last_at"],
    )


def downgrade():
    op.drop_table("plan_blocked_calls")
