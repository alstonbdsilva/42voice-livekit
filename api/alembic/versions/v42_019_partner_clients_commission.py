"""Partner/client separation and partner commission (partner-design.md section 2).

Revision ID: v42_019
Revises: v42_018
"""

import json

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "v42_019"
down_revision = "v42_018"
branch_labels = None
depends_on = None

NOW = sa.text("now()")
TZ = sa.DateTime(timezone=True)

TIERS = [
    {"name": "Bronze", "min_gbp_minor": 0, "package_bps": 1500, "topup_bps": 1000},
    {"name": "Silver", "min_gbp_minor": 200000, "package_bps": 2000, "topup_bps": 1200},
    {"name": "Gold", "min_gbp_minor": 1000000, "package_bps": 2500, "topup_bps": 1500},
]
PAID_COLS = "ARRAY['status','paid_at','paid_by','paid_reference','paid_note']"


def upgrade():
    # --- organizations -------------------------------------------------------
    op.add_column(
        "organizations",
        sa.Column(
            "partner_org_id",
            sa.Integer(),
            sa.ForeignKey("organizations.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    op.add_column("organizations", sa.Column("partner_linked_at", TZ, nullable=True))
    op.add_column(
        "organizations", sa.Column("commission_package_bps_override", sa.Integer(), nullable=True)
    )
    op.add_column(
        "organizations", sa.Column("commission_topup_bps_override", sa.Integer(), nullable=True)
    )
    op.create_index("ix_organizations_partner_org_id", "organizations", ["partner_org_id"])
    for col in ("package", "topup"):
        op.create_check_constraint(
            f"ck_organizations_commission_{col}_bps",
            "organizations",
            f"commission_{col}_bps_override IS NULL "
            f"OR commission_{col}_bps_override BETWEEN 0 AND 10000",
        )
    op.create_check_constraint(
        "ck_organizations_partner_link",
        "organizations",
        "partner_org_id IS NULL OR (partner_org_id <> id AND org_type = 'customer')",
    )

    # --- plans ---------------------------------------------------------------
    op.add_column("plans", sa.Column("commission_category", sa.String(16), nullable=True))
    op.create_check_constraint(
        "ck_plans_commission_category",
        "plans",
        "commission_category IS NULL OR commission_category IN ('package','topup')",
    )

    # --- commission_statements (before accruals: accruals FK to it) -----------
    op.create_table(
        "commission_statements",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "partner_org_id",
            sa.Integer(),
            sa.ForeignKey("organizations.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("period", sa.CHAR(7), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="closed"),
        sa.Column("tier_name", sa.String(64), nullable=False),
        sa.Column("revenue_gbp_minor", sa.BigInteger(), nullable=False),
        sa.Column("package_rate_bps", sa.Integer(), nullable=False),
        sa.Column("topup_rate_bps", sa.Integer(), nullable=False),
        sa.Column("override_applied", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("tiers", postgresql.JSONB(), nullable=False),
        sa.Column("fx_rates", postgresql.JSONB(), nullable=False),
        sa.Column("totals", postgresql.JSONB(), nullable=False),
        sa.Column("closed_at", TZ, nullable=False, server_default=NOW),
        sa.Column("closed_by", sa.Integer(), nullable=True),
        sa.Column("paid_at", TZ, nullable=True),
        sa.Column("paid_by", sa.Integer(), nullable=True),
        sa.Column("paid_reference", sa.Text(), nullable=True),
        sa.Column("paid_note", sa.Text(), nullable=True),
        sa.UniqueConstraint("partner_org_id", "period", name="uq_commission_statements_period"),
        sa.CheckConstraint("status IN ('closed','paid')", name="ck_commission_statements_status"),
    )

    # --- commission_accruals ---------------------------------------------------
    op.create_table(
        "commission_accruals",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "partner_org_id",
            sa.Integer(),
            sa.ForeignKey("organizations.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("client_org_id", sa.Integer(), nullable=False),
        sa.Column(
            "payment_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("payments.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("category", sa.String(16), nullable=False),
        sa.Column("period", sa.CHAR(7), nullable=False),
        sa.Column("paid_at", TZ, nullable=True),
        sa.Column("currency", sa.CHAR(3), nullable=False),
        sa.Column("net_minor", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("gbp_minor", sa.BigInteger(), nullable=True),
        sa.Column("rate_bps", sa.Integer(), nullable=True),
        sa.Column("commission_minor", sa.BigInteger(), nullable=True),
        sa.Column(
            "statement_id",
            sa.Integer(),
            sa.ForeignKey("commission_statements.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("voided_at", TZ, nullable=True),
        sa.Column("memo", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("created_at", TZ, nullable=False, server_default=NOW),
        sa.UniqueConstraint("idempotency_key", name="uq_commission_accruals_idem"),
        sa.CheckConstraint(
            "kind IN ('earn','clawback','reinstate','adjustment')",
            name="ck_commission_accruals_kind",
        ),
        sa.CheckConstraint(
            "category IN ('package','topup')", name="ck_commission_accruals_category"
        ),
    )
    op.create_index(
        "ix_commission_accruals_open",
        "commission_accruals",
        ["partner_org_id", "period"],
        postgresql_where=sa.text("statement_id IS NULL"),
    )
    op.create_index("ix_commission_accruals_statement", "commission_accruals", ["statement_id"])
    op.create_index("ix_commission_accruals_payment", "commission_accruals", ["payment_id"])

    # --- org_migration_log -----------------------------------------------------
    op.create_table(
        "org_migration_log",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("batch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("partner_org_id", sa.Integer(), nullable=False),
        sa.Column("client_user_id", sa.Integer(), nullable=True),
        sa.Column("client_org_id", sa.Integer(), nullable=True),
        sa.Column("table_name", sa.String(64), nullable=False),
        sa.Column("row_pk", sa.Text(), nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("old_value", postgresql.JSONB(), nullable=True),
        sa.Column("new_value", postgresql.JSONB(), nullable=True),
        sa.Column("created_at", TZ, nullable=False, server_default=NOW),
        sa.Column("rolled_back_at", TZ, nullable=True),
        sa.CheckConstraint(
            "action IN ('create_org','move','copy','rewrite','membership')",
            name="ck_org_migration_log_action",
        ),
    )
    op.create_index("ix_org_migration_log_batch", "org_migration_log", ["batch_id"])

    # --- immutability triggers -------------------------------------------------
    op.execute(
        f"""
        CREATE FUNCTION commission_statements_guard() RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'DELETE on commission_statements is not allowed';
            END IF;
            IF OLD.status = 'closed' AND NEW.status = 'paid'
               AND (to_jsonb(NEW) - {PAID_COLS}) = (to_jsonb(OLD) - {PAID_COLS}) THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'commission_statements are immutable once closed (only closed -> paid)';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        "CREATE TRIGGER trg_commission_statements_guard "
        "BEFORE UPDATE OR DELETE ON commission_statements "
        "FOR EACH ROW EXECUTE FUNCTION commission_statements_guard()"
    )
    # payment_id -> NULL (payment row deleted with its org) is the one allowed edit.
    op.execute(
        """
        CREATE FUNCTION commission_accruals_guard() RETURNS trigger AS $$
        BEGIN
            IF OLD.statement_id IS NULL THEN
                IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
                RETURN NEW;
            END IF;
            IF TG_OP = 'UPDATE' AND NEW.payment_id IS NULL
               AND (to_jsonb(NEW) - 'payment_id') = (to_jsonb(OLD) - 'payment_id') THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION '% on a statemented commission_accruals row is not allowed', TG_OP;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        "CREATE TRIGGER trg_commission_accruals_guard "
        "BEFORE UPDATE OR DELETE ON commission_accruals "
        "FOR EACH ROW EXECUTE FUNCTION commission_accruals_guard()"
    )

    # --- default tiers ---------------------------------------------------------
    op.get_bind().execute(
        sa.text(
            "INSERT INTO plan_settings (key, value, updated_at) "
            "VALUES ('commission.tiers', CAST(:v AS json), now()) ON CONFLICT (key) DO NOTHING"
        ),
        {"v": json.dumps(TIERS)},
    )

    # --- customer orgs without an owner --------------------------------------
    # Self-signup orgs were created without created_by_user_id, so nobody passed
    # require_billing_admin and billing emails had no recipient. Earliest member owns it.
    # Not reverted on downgrade (owners set since then can't be told apart).
    op.execute(
        """
        UPDATE organizations o SET created_by_user_id = m.user_id
        FROM (SELECT organization_id, MIN(user_id) AS user_id
              FROM organization_users GROUP BY organization_id) m
        WHERE m.organization_id = o.id
          AND o.org_type = 'customer'
          AND o.created_by_user_id IS NULL
        """
    )


def downgrade():
    n = op.get_bind().execute(
        sa.text("SELECT count(*) FROM organizations WHERE partner_org_id IS NOT NULL")
    ).scalar()
    if n:
        raise RuntimeError(
            f"Refusing to downgrade v42_019: {n} organization(s) have partner_org_id set"
        )
    op.execute("DELETE FROM plan_settings WHERE key = 'commission.tiers'")
    op.execute("DROP TRIGGER IF EXISTS trg_commission_accruals_guard ON commission_accruals")
    op.execute("DROP TRIGGER IF EXISTS trg_commission_statements_guard ON commission_statements")
    op.drop_table("org_migration_log")
    op.drop_table("commission_accruals")
    op.drop_table("commission_statements")
    op.execute("DROP FUNCTION IF EXISTS commission_accruals_guard()")
    op.execute("DROP FUNCTION IF EXISTS commission_statements_guard()")
    op.drop_constraint("ck_plans_commission_category", "plans", type_="check")
    op.drop_column("plans", "commission_category")
    op.drop_constraint("ck_organizations_partner_link", "organizations", type_="check")
    op.drop_constraint("ck_organizations_commission_topup_bps", "organizations", type_="check")
    op.drop_constraint("ck_organizations_commission_package_bps", "organizations", type_="check")
    op.drop_index("ix_organizations_partner_org_id", table_name="organizations")
    for c in (
        "commission_topup_bps_override",
        "commission_package_bps_override",
        "partner_linked_at",
        "partner_org_id",
    ):
        op.drop_column("organizations", c)
