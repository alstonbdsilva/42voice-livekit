"""Add platform configurations, org platform config, presets, subscriptions, and voice catalog tables.

Revision ID: c0nv0z3nt001
Revises: 3a7b91c5d402
"""

import sqlalchemy as sa
from alembic import op

revision = "c0nv0z3nt001"
down_revision = "3a7b91c5d402"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "voice_catalog",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("voice_id", sa.String(length=128), nullable=False),
        sa.Column("language", sa.String(length=16), server_default="en", nullable=False),
        sa.Column("gender", sa.String(length=16), nullable=True),
        sa.Column("accent", sa.String(length=64), nullable=True),
        sa.Column("preview_audio_url", sa.String(length=512), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("provider", "voice_id", name="uq_voice_catalog_provider_voice"),
    )
    op.create_index("ix_voice_catalog_id", "voice_catalog", ["id"], unique=False)
    op.create_index("ix_voice_catalog_is_active", "voice_catalog", ["is_active"], unique=False)
    op.create_index("ix_voice_catalog_language", "voice_catalog", ["language"], unique=False)
    op.create_index("ix_voice_catalog_provider", "voice_catalog", ["provider"], unique=False)

    op.create_table(
        "org_platform_config",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("llm_config", sa.JSON(), nullable=False),
        sa.Column("stt_config", sa.JSON(), nullable=False),
        sa.Column("tts_config", sa.JSON(), nullable=False),
        sa.Column("model_configuration_v2", sa.JSON(), nullable=True),
        sa.Column("allowed_voice_ids", sa.JSON(), nullable=False),
        sa.Column("channels_enabled", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id"),
    )
    op.create_index("ix_org_platform_config_id", "org_platform_config", ["id"], unique=False)
    op.create_index("ix_org_platform_config_org_id", "org_platform_config", ["organization_id"], unique=False)

    op.create_table(
        "org_subscriptions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("plan_name", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("included_minutes", sa.Integer(), nullable=False),
        sa.Column("included_messages", sa.Integer(), nullable=False),
        sa.Column("price_per_extra_minute", sa.Numeric(precision=10, scale=4), nullable=False),
        sa.Column("price_per_extra_message", sa.Numeric(precision=10, scale=4), nullable=False),
        sa.Column("current_period_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("current_period_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id"),
    )
    op.create_index("ix_org_subscriptions_id", "org_subscriptions", ["id"], unique=False)
    op.create_index("ix_org_subscriptions_org_id", "org_subscriptions", ["organization_id"], unique=False)
    op.create_index("ix_org_subscriptions_status", "org_subscriptions", ["status"], unique=False)

    op.create_table(
        "platform_configurations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("value", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key", name="uq_platform_configurations_key"),
    )
    op.create_index("ix_platform_configurations_id", "platform_configurations", ["id"], unique=False)

    op.create_table(
        "platform_model_configurations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("description", sa.String(length=512), nullable=True),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("is_default", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("sort_order", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_platform_model_configurations_id", "platform_model_configurations", ["id"], unique=False)
    op.create_index("ix_platform_model_configurations_is_active", "platform_model_configurations", ["is_active"], unique=False)


def downgrade():
    op.drop_index("ix_platform_model_configurations_is_active", table_name="platform_model_configurations")
    op.drop_index("ix_platform_model_configurations_id", table_name="platform_model_configurations")
    op.drop_table("platform_model_configurations")

    op.drop_index("ix_platform_configurations_id", table_name="platform_configurations")
    op.drop_table("platform_configurations")

    op.drop_index("ix_org_subscriptions_status", table_name="org_subscriptions")
    op.drop_index("ix_org_subscriptions_org_id", table_name="org_subscriptions")
    op.drop_index("ix_org_subscriptions_id", table_name="org_subscriptions")
    op.drop_table("org_subscriptions")

    op.drop_index("ix_org_platform_config_org_id", table_name="org_platform_config")
    op.drop_index("ix_org_platform_config_id", table_name="org_platform_config")
    op.drop_table("org_platform_config")

    op.drop_index("ix_voice_catalog_provider", table_name="voice_catalog")
    op.drop_index("ix_voice_catalog_language", table_name="voice_catalog")
    op.drop_index("ix_voice_catalog_is_active", table_name="voice_catalog")
    op.drop_index("ix_voice_catalog_id", table_name="voice_catalog")
    op.drop_table("voice_catalog")
