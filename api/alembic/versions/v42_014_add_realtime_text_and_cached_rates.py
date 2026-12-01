"""Add cached and text token prices to the provider rate card.

Speech-to-speech sessions report audio, text and cached tokens separately and
each is billed differently. ``input_usd_per_1m`` / ``output_usd_per_1m`` stay
the audio prices. The seeded values were read from OpenAI's pricing page on
2026-11-27.

Revision ID: v42_014
Revises: v42_013
"""

import sqlalchemy as sa
from alembic import op

revision = "v42_014"
down_revision = "v42_013"
branch_labels = None
depends_on = None

COLUMNS = (
    "cached_input_usd_per_1m",
    "text_input_usd_per_1m",
    "text_cached_input_usd_per_1m",
    "text_output_usd_per_1m",
)

# model: (cached audio in, text in, cached text in, text out) per 1M tokens
RATES = {
    "gpt-realtime-2.1-mini": (0.30, 0.60, 0.06, 2.40),
    "gpt-realtime-2.1": (0.40, 4.00, 0.40, 24.00),
    "gpt-realtime-2": (0.40, 4.00, 0.40, 24.00),
}


def upgrade():
    for column in COLUMNS:
        op.add_column("provider_rates", sa.Column(column, sa.Numeric(14, 5)))

    rates = sa.table(
        "provider_rates",
        sa.column("service_type", sa.String),
        sa.column("provider", sa.String),
        sa.column("model", sa.String),
        *[sa.column(column, sa.Numeric) for column in COLUMNS],
    )
    for model, values in RATES.items():
        op.execute(
            rates.update()
            .where(
                rates.c.service_type == "realtime",
                rates.c.provider == "openai_realtime",
                rates.c.model == model,
            )
            .values(dict(zip(COLUMNS, values)))
        )


def downgrade():
    for column in reversed(COLUMNS):
        op.drop_column("provider_rates", column)
