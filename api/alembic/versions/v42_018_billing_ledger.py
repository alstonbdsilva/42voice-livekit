"""Billing: accounts, prices, payments, subscriptions, ledger, webhook events.

Creates every table of billing-design.md section 2 (plus
billing_accounts.ledger_since). Old plan_purchases / plan_usage are untouched.

Revision ID: v42_018
Revises: v42_017
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "v42_018"
down_revision = "v42_017"
branch_labels = None
depends_on = None

NOW = sa.text("now()")
TZ = sa.DateTime(timezone=True)


def _created_at():
    return sa.Column("created_at", TZ, nullable=False, server_default=NOW)


def _org_fk():
    return sa.Column(
        "organization_id",
        sa.Integer(),
        sa.ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )


def upgrade():
    # --- plans: kind / interval -------------------------------------------
    op.add_column(
        "plans",
        sa.Column("kind", sa.String(16), nullable=False, server_default="pack"),
    )
    op.add_column(
        "plans",
        sa.Column("interval", sa.String(16), nullable=False, server_default="one_time"),
    )
    op.create_check_constraint("ck_plans_kind", "plans", "kind IN ('pack','subscription')")
    op.create_check_constraint(
        "ck_plans_interval", "plans", "\"interval\" IN ('one_time','month','year')"
    )
    op.create_check_constraint(
        "ck_plans_kind_interval",
        "plans",
        "(kind = 'pack') = (\"interval\" = 'one_time')",
    )

    # --- billing_accounts (default_payment_method_id FK added below) --------
    op.create_table(
        "billing_accounts",
        sa.Column(
            "organization_id",
            sa.Integer(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("entity", sa.String(8), nullable=True),
        sa.Column("country", sa.CHAR(2), nullable=True),
        sa.Column("currency", sa.CHAR(3), nullable=True),
        sa.Column("bound_at", TZ, nullable=True),
        sa.Column("provider_customer_id", sa.Text(), nullable=True),
        sa.Column("livemode", sa.Boolean(), nullable=True),
        sa.Column("billing_name", sa.Text(), nullable=True),
        sa.Column("billing_address", postgresql.JSONB(), nullable=True),
        sa.Column("tax_id", sa.Text(), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="trialing"),
        sa.Column("status_changed_at", TZ, nullable=True),
        sa.Column("trial_ends_at", TZ, nullable=True),
        sa.Column("trial_denied_reason", sa.Text(), nullable=True),
        sa.Column("default_payment_method_id", sa.Integer(), nullable=True),
        sa.Column("auto_topup_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("auto_topup_threshold_minutes", sa.Numeric(14, 3), nullable=True),
        sa.Column("auto_topup_plan_price_id", sa.Integer(), nullable=True),
        sa.Column("auto_topup_monthly_cap", sa.Integer(), nullable=True),
        sa.Column("auto_topup_failures", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("region_flag", sa.Boolean(), nullable=False, server_default=sa.false()),
        # Set by the backfill (slice 4): the instant the org entered the ledger.
        sa.Column("ledger_since", TZ, nullable=True),
        _created_at(),
        sa.Column("updated_at", TZ, nullable=False, server_default=NOW),
        sa.CheckConstraint("entity IN ('uk','in')", name="ck_billing_accounts_entity"),
        sa.CheckConstraint(
            "status IN ('trialing','active','past_due','read_only')",
            name="ck_billing_accounts_status",
        ),
    )

    # --- plan_prices -----------------------------------------------------
    op.create_table(
        "plan_prices",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "plan_id", sa.Integer(), sa.ForeignKey("plans.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("currency", sa.CHAR(3), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("provider_price_id", sa.Text(), nullable=True),
        sa.Column("provider_livemode", sa.Boolean(), nullable=True),
        _created_at(),
        sa.CheckConstraint("amount_minor >= 0", name="ck_plan_prices_amount"),
    )
    op.create_index(
        "uq_plan_prices_active",
        "plan_prices",
        ["plan_id", "currency"],
        unique=True,
        postgresql_where=sa.text("active"),
    )
    op.create_foreign_key(
        "fk_billing_accounts_topup_price",
        "billing_accounts",
        "plan_prices",
        ["auto_topup_plan_price_id"],
        ["id"],
        ondelete="SET NULL",
    )

    # --- payment_methods ---------------------------------------------------
    op.create_table(
        "payment_methods",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        _org_fk(),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column("provider_pm_id", sa.Text(), nullable=False),
        sa.Column("livemode", sa.Boolean(), nullable=False),
        sa.Column("type", sa.String(32), nullable=False),
        sa.Column("brand", sa.String(32), nullable=True),
        sa.Column("last4", sa.String(4), nullable=True),
        sa.Column("exp_month", sa.Integer(), nullable=True),
        sa.Column("exp_year", sa.Integer(), nullable=True),
        sa.Column("fingerprint", sa.Text(), nullable=True),
        sa.Column("country", sa.CHAR(2), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        _created_at(),
        sa.UniqueConstraint("provider", "provider_pm_id", name="uq_payment_methods_provider_pm"),
        sa.CheckConstraint("status IN ('active','detached')", name="ck_payment_methods_status"),
    )
    op.create_index("ix_payment_methods_org", "payment_methods", ["organization_id"])
    op.create_foreign_key(
        "fk_billing_accounts_default_pm",
        "billing_accounts",
        "payment_methods",
        ["default_payment_method_id"],
        ["id"],
        ondelete="SET NULL",
    )

    # --- subscriptions -----------------------------------------------------
    op.create_table(
        "subscriptions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        _org_fk(),
        sa.Column("plan_id", sa.Integer(), sa.ForeignKey("plans.id"), nullable=False),
        sa.Column("plan_price_id", sa.Integer(), sa.ForeignKey("plan_prices.id"), nullable=False),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column("provider_subscription_id", sa.Text(), nullable=False),
        sa.Column("livemode", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("current_period_start", TZ, nullable=True),
        sa.Column("current_period_end", TZ, nullable=True),
        sa.Column("cancel_at_period_end", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("canceled_at", TZ, nullable=True),
        sa.Column("last_event_at", TZ, nullable=True),
        _created_at(),
        sa.UniqueConstraint("provider_subscription_id", name="uq_subscriptions_provider_sub"),
        sa.CheckConstraint(
            "status IN ('incomplete','active','past_due','canceled')",
            name="ck_subscriptions_status",
        ),
    )
    op.create_index(
        "uq_subscriptions_one_live_per_org",
        "subscriptions",
        ["organization_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('active','past_due')"),
    )

    # --- payments ----------------------------------------------------------
    op.create_table(
        "payments",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        _org_fk(),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column("livemode", sa.Boolean(), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("plan_id", sa.Integer(), sa.ForeignKey("plans.id", ondelete="SET NULL"), nullable=True),
        sa.Column("plan_price_id", sa.Integer(), sa.ForeignKey("plan_prices.id", ondelete="SET NULL"), nullable=True),
        sa.Column("subscription_id", sa.Integer(), sa.ForeignKey("subscriptions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("tax_minor", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("currency", sa.CHAR(3), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("provider_checkout_id", sa.Text(), nullable=True),
        sa.Column("provider_payment_id", sa.Text(), nullable=True),
        sa.Column("provider_invoice_id", sa.Text(), nullable=True),
        sa.Column("invoice_number", sa.String(64), nullable=True),
        sa.Column("invoice_url", sa.Text(), nullable=True),
        sa.Column("receipt_url", sa.Text(), nullable=True),
        sa.Column("payment_method_summary", sa.Text(), nullable=True),
        sa.Column("failure_code", sa.Text(), nullable=True),
        sa.Column("refunded_minor", sa.BigInteger(), nullable=False, server_default="0"),
        _created_at(),
        sa.Column("paid_at", TZ, nullable=True),
        sa.CheckConstraint(
            "kind IN ('pack','subscription_initial','subscription_renewal',"
            "'auto_topup','setup','migration')",
            name="ck_payments_kind",
        ),
        sa.CheckConstraint(
            "status IN ('pending','requires_action','succeeded','failed','expired',"
            "'refunded','needs_review')",
            name="ck_payments_status",
        ),
    )
    op.create_index(
        "ix_payments_org_created", "payments", ["organization_id", sa.text("created_at DESC")]
    )
    op.create_index(
        "uq_payments_provider_payment",
        "payments",
        ["provider", "provider_payment_id"],
        unique=True,
        postgresql_where=sa.text("provider_payment_id IS NOT NULL"),
    )
    op.create_index(
        "uq_payments_provider_invoice",
        "payments",
        ["provider", "provider_invoice_id"],
        unique=True,
        postgresql_where=sa.text("provider_invoice_id IS NOT NULL"),
    )

    # --- ledger_grants -----------------------------------------------------
    op.create_table(
        "ledger_grants",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        _org_fk(),
        sa.Column("unit", sa.String(8), nullable=False, server_default="min"),
        sa.Column("amount", sa.Numeric(18, 3), nullable=False),
        sa.Column("remaining", sa.Numeric(18, 3), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("payment_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("payments.id", ondelete="SET NULL"), nullable=True),
        sa.Column("subscription_id", sa.Integer(), sa.ForeignKey("subscriptions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("expires_at", TZ, nullable=True),
        sa.Column("revoked_at", TZ, nullable=True),
        _created_at(),
        sa.CheckConstraint(
            "remaining >= 0 AND remaining <= amount", name="ck_ledger_grants_remaining"
        ),
        sa.CheckConstraint(
            "source IN ('trial','pack','subscription','auto_topup','admin','migration')",
            name="ck_ledger_grants_source",
        ),
    )
    op.create_index(
        "ix_ledger_grants_org_expiry",
        "ledger_grants",
        ["organization_id", "expires_at"],
        postgresql_where=sa.text("remaining > 0"),
    )

    # --- ledger_transactions / ledger_entries (append only) -----------------
    op.create_table(
        "ledger_transactions",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        _org_fk(),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("ref_type", sa.Text(), nullable=True),
        sa.Column("ref_id", sa.Text(), nullable=True),
        sa.Column("actor_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("memo", sa.Text(), nullable=True),
        sa.Column("meta", postgresql.JSONB(), nullable=True),
        _created_at(),
        sa.UniqueConstraint("idempotency_key", name="uq_ledger_transactions_idem"),
        sa.CheckConstraint(
            "kind IN ('grant','usage','expiry','refund','adjustment','payment')",
            name="ck_ledger_transactions_kind",
        ),
    )
    op.create_index(
        "ix_ledger_transactions_org", "ledger_transactions", ["organization_id", "id"]
    )

    op.create_table(
        "ledger_entries",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("txn_id", sa.BigInteger(), sa.ForeignKey("ledger_transactions.id"), nullable=False),
        _org_fk(),
        sa.Column("account", sa.String(16), nullable=False),
        sa.Column("unit", sa.String(8), nullable=False),
        sa.Column("amount", sa.Numeric(18, 3), nullable=False),
        sa.Column("grant_id", sa.BigInteger(), sa.ForeignKey("ledger_grants.id"), nullable=True),
        _created_at(),
        sa.CheckConstraint(
            "account IN ('wallet','issued','consumed','expired','clearing','revenue','tax')",
            name="ck_ledger_entries_account",
        ),
    )
    op.create_index(
        "ix_ledger_entries_org_account",
        "ledger_entries",
        ["organization_id", "account", "id"],
    )
    op.create_index("ix_ledger_entries_txn", "ledger_entries", ["txn_id"])
    op.create_index(
        "ix_ledger_entries_grant",
        "ledger_entries",
        ["grant_id"],
        postgresql_where=sa.text("grant_id IS NOT NULL"),
    )

    op.execute(
        """
        CREATE FUNCTION ledger_reject_mutation() RETURNS trigger AS $$
        BEGIN
            -- Account deletion sets this flag (SET LOCAL) for its transaction.
            IF TG_OP <> 'TRUNCATE'
               AND coalesce(current_setting('voice42.ledger_purge', true), '') = 'on' THEN
                IF TG_OP = 'DELETE' THEN
                    RETURN OLD;
                END IF;
                RETURN NEW;
            END IF;
            RAISE EXCEPTION '% on % is not allowed: the ledger is append-only',
                TG_OP, TG_TABLE_NAME;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    for table in ("ledger_transactions", "ledger_entries"):
        op.execute(
            f"CREATE TRIGGER trg_{table}_append_only "
            f"BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION ledger_reject_mutation()"
        )
        op.execute(
            f"CREATE TRIGGER trg_{table}_no_truncate "
            f"BEFORE TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION ledger_reject_mutation()"
        )

    # Checked at commit: every transaction nets to zero per unit.
    op.execute(
        """
        CREATE FUNCTION ledger_check_balanced() RETURNS trigger AS $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM ledger_entries
                WHERE txn_id = NEW.txn_id
                GROUP BY unit
                HAVING SUM(amount) <> 0
            ) THEN
                RAISE EXCEPTION 'ledger transaction % does not balance', NEW.txn_id;
            END IF;
            RETURN NULL;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        "CREATE CONSTRAINT TRIGGER trg_ledger_entries_balanced "
        "AFTER INSERT ON ledger_entries "
        "DEFERRABLE INITIALLY DEFERRED "
        "FOR EACH ROW EXECUTE FUNCTION ledger_check_balanced()"
    )

    # --- usage_reservations --------------------------------------------------
    op.create_table(
        "usage_reservations",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        _org_fk(),
        sa.Column("workflow_run_id", sa.Integer(), nullable=False),
        sa.Column("minutes", sa.Numeric(14, 3), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="held"),
        sa.Column("expires_at", TZ, nullable=False),
        _created_at(),
        sa.Column("settled_at", TZ, nullable=True),
        sa.UniqueConstraint("workflow_run_id", name="uq_usage_reservations_run"),
        sa.CheckConstraint(
            "status IN ('held','settled','released')", name="ck_usage_reservations_status"
        ),
    )
    op.create_index(
        "ix_usage_reservations_org_held",
        "usage_reservations",
        ["organization_id"],
        postgresql_where=sa.text("status = 'held'"),
    )

    # --- provider_webhook_events ----------------------------------------------
    op.create_table(
        "provider_webhook_events",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column("event_id", sa.Text(), nullable=False),
        sa.Column("livemode", sa.Boolean(), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("occurred_at", TZ, nullable=True),
        sa.Column("payload", postgresql.JSONB(), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("received_at", TZ, nullable=False, server_default=NOW),
        sa.Column("processed_at", TZ, nullable=True),
        sa.UniqueConstraint("provider", "event_id", name="uq_provider_webhook_events_event"),
        sa.CheckConstraint(
            "status IN ('pending','processed','ignored','failed')",
            name="ck_provider_webhook_events_status",
        ),
    )
    op.create_index(
        "ix_provider_webhook_events_status",
        "provider_webhook_events",
        ["status", "received_at"],
    )

    # --- trial_grants -----------------------------------------------------------
    op.create_table(
        "trial_grants",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        _org_fk(),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("email_hash", sa.Text(), nullable=False),
        sa.Column("device_hash", sa.Text(), nullable=True),
        sa.Column("ip", postgresql.INET(), nullable=True),
        sa.Column("days", sa.Integer(), nullable=False),
        sa.Column("minutes", sa.Numeric(14, 3), nullable=False),
        sa.Column("granted_at", TZ, nullable=False, server_default=NOW),
        sa.UniqueConstraint("organization_id", name="uq_trial_grants_org"),
        sa.UniqueConstraint("email_hash", name="uq_trial_grants_email_hash"),
    )
    op.create_index("ix_trial_grants_device_hash", "trial_grants", ["device_hash"])


def downgrade():
    for table in (
        "trial_grants",
        "provider_webhook_events",
        "usage_reservations",
        "ledger_entries",
        "ledger_transactions",
        "ledger_grants",
        "payments",
        "subscriptions",
    ):
        op.drop_table(table)
    op.drop_constraint("fk_billing_accounts_default_pm", "billing_accounts", type_="foreignkey")
    op.drop_constraint("fk_billing_accounts_topup_price", "billing_accounts", type_="foreignkey")
    op.drop_table("payment_methods")
    op.drop_table("plan_prices")
    op.drop_table("billing_accounts")
    op.execute("DROP FUNCTION IF EXISTS ledger_check_balanced()")
    op.execute("DROP FUNCTION IF EXISTS ledger_reject_mutation()")
    op.drop_constraint("ck_plans_kind_interval", "plans", type_="check")
    op.drop_constraint("ck_plans_interval", "plans", type_="check")
    op.drop_constraint("ck_plans_kind", "plans", type_="check")
    op.drop_column("plans", "interval")
    op.drop_column("plans", "kind")
