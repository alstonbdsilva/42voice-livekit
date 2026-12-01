"""Add sellable minutes plans, the provider rate card and the minutes wallet.

Seeds the rate card with prices read from the providers' own pricing pages on
2026-11-24 (rows marked ``verified`` come straight from a page; the others are
derived or estimated and say so in ``notes``), plus three starter plans priced
at cost + 30% for the platform's default voice stack
(OpenAI gpt-realtime-2.1-mini + Twilio India mobile).

Revision ID: v42_010
Revises: c0nv0z3nt009
"""

import sqlalchemy as sa
from alembic import op

revision = "v42_010"
down_revision = "c0nv0z3nt009"
branch_labels = None
depends_on = None

OPENAI_PRICING = "https://developers.openai.com/api/docs/pricing"
DEEPGRAM_PRICING = "https://deepgram.com/pricing"
ELEVEN_PRICING = "https://elevenlabs.io/pricing/api"
CARTESIA_PRICING = "https://cartesia.ai/pricing"
TWILIO_IN = "https://www.twilio.com/en-us/voice/pricing/in"
TWILIO_US = "https://www.twilio.com/en-us/voice/pricing/us"

# (service_type, provider, model, in/1M, out/1M, per_min, per_1M_chars, verified, source, notes)
RATES = [
    ("llm", "openai", "gpt-4.1", 2.0, 8.0, None, None, True, OPENAI_PRICING, "Standard tier, uncached input"),
    ("llm", "openai", "gpt-4.1-mini", 0.4, 1.6, None, None, True, OPENAI_PRICING, "Standard tier, uncached input"),
    ("llm", "openai", "gpt-5", 1.25, 10.0, None, None, True, OPENAI_PRICING, "Standard tier, uncached input"),
    ("llm", "openai", "gpt-5-mini", 0.25, 2.0, None, None, True, OPENAI_PRICING, "Standard tier, uncached input"),
    ("llm", "openai", "gpt-5-nano", 0.05, 0.4, None, None, True, OPENAI_PRICING, "Standard tier, uncached input"),
    ("stt", "deepgram", "nova-3-general", None, None, 0.0077, None, True, DEEPGRAM_PRICING, "Nova-3 streaming at the regular rate; Deepgram currently runs a promo at $0.0048/min"),
    ("stt", "openai", "gpt-4o-transcribe", None, None, 0.006, None, True, OPENAI_PRICING, "OpenAI's own per-minute estimate"),
    ("tts", "elevenlabs", "eleven_flash_v2_5", None, None, None, 40.0, True, ELEVEN_PRICING, "$0.04 per 1K characters"),
    ("tts", "deepgram", "aura-2", None, None, None, 30.0, True, DEEPGRAM_PRICING, "$0.030 per 1K characters"),
    ("tts", "cartesia", "sonic-3", None, None, None, 65.0, False, CARTESIA_PRICING, "Derived: Pro overage $65 per 1M credits at 1 credit per character; no pay-as-you-go price is published"),
    ("tts", "cartesia", "sonic-3.5", None, None, None, 65.0, False, CARTESIA_PRICING, "Derived: Pro overage $65 per 1M credits at 1 credit per character; no pay-as-you-go price is published"),
    ("tts", "cartesia", "sonic-3.6", None, None, None, 65.0, False, CARTESIA_PRICING, "Derived: Pro overage $65 per 1M credits at 1 credit per character; no pay-as-you-go price is published"),
    ("tts", "openai", "gpt-4o-mini-tts", None, None, 0.015, None, False, OPENAI_PRICING, "Estimate: OpenAI lists audio output at $12 per 1M tokens but no per-minute figure"),
    ("realtime", "openai_realtime", "gpt-realtime-2.1-mini", 10.0, 20.0, None, None, True, OPENAI_PRICING, "Audio tokens: $10 in / $20 out per 1M"),
    ("realtime", "openai_realtime", "gpt-realtime-2.1", 32.0, 64.0, None, None, True, OPENAI_PRICING, "Audio tokens: $32 in / $64 out per 1M"),
    ("realtime", "openai_realtime", "gpt-realtime-2", 32.0, 64.0, None, None, True, OPENAI_PRICING, "Audio tokens: $32 in / $64 out per 1M"),
    ("realtime", "openai_realtime", "gpt-live-1", None, None, 0.05, None, True, OPENAI_PRICING, "Flat $0.05 per active minute (standby $0.02 per minute is not counted)"),
    ("telephony", "twilio", "india_outbound_mobile", None, None, 0.0496, None, True, TWILIO_IN, "Outbound to India mobile"),
    ("telephony", "twilio", "india_outbound_landline", None, None, 0.0699, None, True, TWILIO_IN, "Outbound to India landline"),
    ("telephony", "twilio", "us_outbound", None, None, 0.014, None, True, TWILIO_US, "Outbound to US / Canada"),
    ("telephony", "twilio", "us_inbound_local", None, None, 0.0085, None, True, TWILIO_US, "Inbound on a US local number (number rent not included)"),
]

# Default stack: realtime-mini audio, 600 in / 600 out tokens per minute with a
# 50% context overhead = $0.027, plus India mobile at $0.0496 = $0.0766/min.
DEFAULT_COST_PER_MINUTE = 0.0766
DEFAULT_MARKUP = 30
DEFAULT_STACK = {
    "mode": "realtime",
    "realtime": {"provider": "openai_realtime", "model": "gpt-realtime-2.1-mini"},
    "telephony": {"provider": "twilio", "model": "india_outbound_mobile"},
}
# price = ceil(minutes x 0.0766 x 1.30 x 100) cents
PLANS = [
    ("Starter", "Try 42voice with a small bundle of call minutes.", 300, 30, 2988, 1),
    ("Growth", "For teams running agents every day.", 1000, 30, 9958, 2),
    ("Pro", "High volume, valid for two months.", 3000, 60, 29874, 3),
]


def upgrade():
    op.create_table(
        "provider_rates",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("service_type", sa.String(16), nullable=False),
        sa.Column("provider", sa.String(64), nullable=False),
        sa.Column("model", sa.String(128), nullable=False),
        sa.Column("input_usd_per_1m", sa.Numeric(14, 5)),
        sa.Column("output_usd_per_1m", sa.Numeric(14, 5)),
        sa.Column("usd_per_minute", sa.Numeric(12, 6)),
        sa.Column("usd_per_1m_chars", sa.Numeric(14, 5)),
        sa.Column("notes", sa.Text),
        sa.Column("verified", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("source_url", sa.String(512)),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint(
            "service_type", "provider", "model", name="uq_provider_rates_service_model"
        ),
    )
    op.create_index("ix_provider_rates_id", "provider_rates", ["id"])

    op.create_table(
        "plan_settings",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("value", sa.JSON, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
    )

    op.create_table(
        "plans",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("description", sa.String(512)),
        sa.Column("minutes", sa.Integer, nullable=False),
        sa.Column("validity_days", sa.Integer, nullable=False, server_default=sa.text("30")),
        sa.Column("price_usd_cents", sa.Integer, nullable=False),
        sa.Column("cost_per_minute_usd", sa.Numeric(12, 6)),
        sa.Column("markup_percent", sa.Numeric(6, 2)),
        sa.Column("stack", sa.JSON),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.text("true")),
        sa.Column("sort_order", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column(
            "created_by_user_id",
            sa.Integer,
            sa.ForeignKey("users.id", ondelete="SET NULL"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_plans_id", "plans", ["id"])

    op.create_table(
        "plan_purchases",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "organization_id",
            sa.Integer,
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("plan_id", sa.Integer, sa.ForeignKey("plans.id", ondelete="SET NULL")),
        sa.Column("plan_name", sa.String(128), nullable=False),
        sa.Column("minutes", sa.Numeric(12, 3), nullable=False),
        sa.Column("minutes_remaining", sa.Numeric(12, 3), nullable=False, server_default=sa.text("0")),
        sa.Column("validity_days", sa.Integer, nullable=False),
        sa.Column("price_usd_cents", sa.Integer, nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("stripe_session_id", sa.String(255), unique=True),
        sa.Column("stripe_payment_intent", sa.String(255)),
        sa.Column("paid_at", sa.DateTime(timezone=True)),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_plan_purchases_id", "plan_purchases", ["id"])
    op.create_index(
        "ix_plan_purchases_org_status", "plan_purchases", ["organization_id", "status"]
    )

    op.create_table(
        "plan_usage",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "organization_id",
            sa.Integer,
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("workflow_run_id", sa.Integer, nullable=False, unique=True),
        sa.Column("minutes", sa.Numeric(12, 3), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_plan_usage_id", "plan_usage", ["id"])
    op.create_index("ix_plan_usage_org", "plan_usage", ["organization_id"])

    rates = sa.table(
        "provider_rates",
        sa.column("service_type", sa.String),
        sa.column("provider", sa.String),
        sa.column("model", sa.String),
        sa.column("input_usd_per_1m", sa.Numeric),
        sa.column("output_usd_per_1m", sa.Numeric),
        sa.column("usd_per_minute", sa.Numeric),
        sa.column("usd_per_1m_chars", sa.Numeric),
        sa.column("verified", sa.Boolean),
        sa.column("source_url", sa.String),
        sa.column("notes", sa.Text),
    )
    op.bulk_insert(
        rates,
        [
            {
                "service_type": s,
                "provider": p,
                "model": m,
                "input_usd_per_1m": i,
                "output_usd_per_1m": o,
                "usd_per_minute": pm,
                "usd_per_1m_chars": ch,
                "verified": v,
                "source_url": url,
                "notes": notes,
            }
            for (s, p, m, i, o, pm, ch, v, url, notes) in RATES
        ],
    )

    plans = sa.table(
        "plans",
        sa.column("name", sa.String),
        sa.column("description", sa.String),
        sa.column("minutes", sa.Integer),
        sa.column("validity_days", sa.Integer),
        sa.column("price_usd_cents", sa.Integer),
        sa.column("cost_per_minute_usd", sa.Numeric),
        sa.column("markup_percent", sa.Numeric),
        sa.column("stack", sa.JSON),
        sa.column("is_active", sa.Boolean),
        sa.column("sort_order", sa.Integer),
    )
    op.bulk_insert(
        plans,
        [
            {
                "name": name,
                "description": desc,
                "minutes": minutes,
                "validity_days": days,
                "price_usd_cents": cents,
                "cost_per_minute_usd": DEFAULT_COST_PER_MINUTE,
                "markup_percent": DEFAULT_MARKUP,
                "stack": DEFAULT_STACK,
                "is_active": True,
                "sort_order": order,
            }
            for (name, desc, minutes, days, cents, order) in PLANS
        ],
    )


def downgrade():
    op.drop_table("plan_usage")
    op.drop_table("plan_purchases")
    op.drop_table("plans")
    op.drop_table("plan_settings")
    op.drop_table("provider_rates")
