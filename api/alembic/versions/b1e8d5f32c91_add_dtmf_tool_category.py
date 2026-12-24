"""Add DTMF tool category.

Revision ID: b1e8d5f32c91
Revises: a9d7c4e21b80
"""

from alembic import op
from alembic_postgresql_enum import TableReference

revision = "b1e8d5f32c91"
down_revision = "a9d7c4e21b80"
branch_labels = None
depends_on = None

_WITH_DTMF = [
    "http_api",
    "end_call",
    "transfer_call",
    "transfer_agent",
    "calculator",
    "dtmf",
    "native",
    "integration",
    "mcp",
]
_WITHOUT_DTMF = [
    "http_api",
    "end_call",
    "transfer_call",
    "transfer_agent",
    "calculator",
    "native",
    "integration",
    "mcp",
]


def _sync(values: list[str]) -> None:
    op.sync_enum_values(
        enum_schema="public",
        enum_name="tool_category",
        new_values=values,
        affected_columns=[
            TableReference(
                table_schema="public", table_name="tools", column_name="category"
            )
        ],
        enum_values_to_rename=[],
    )


def upgrade() -> None:
    _sync(_WITH_DTMF)


def downgrade() -> None:
    _sync(_WITHOUT_DTMF)
