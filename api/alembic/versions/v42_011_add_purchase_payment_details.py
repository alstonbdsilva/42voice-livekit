"""Keep payment details on each plan purchase so an invoice can be shown.

Revision ID: v42_011
Revises: v42_010
"""

import sqlalchemy as sa
from alembic import op

revision = "v42_011"
down_revision = "v42_010"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("plan_purchases", sa.Column("invoice_number", sa.String(32)))
    op.add_column("plan_purchases", sa.Column("amount_paid_cents", sa.Integer))
    op.add_column(
        "plan_purchases",
        sa.Column("currency", sa.String(8), nullable=False, server_default="usd"),
    )
    op.add_column("plan_purchases", sa.Column("customer_name", sa.String(255)))
    op.add_column("plan_purchases", sa.Column("customer_email", sa.String(255)))
    op.add_column("plan_purchases", sa.Column("payment_method", sa.String(64)))
    op.add_column("plan_purchases", sa.Column("receipt_url", sa.String(1024)))
    op.create_index(
        "ix_plan_purchases_invoice_number",
        "plan_purchases",
        ["invoice_number"],
        unique=True,
    )
    # Purchases paid before this migration still deserve an invoice number.
    op.execute(
        """
        UPDATE plan_purchases
           SET invoice_number = 'INV-' || to_char(paid_at, 'YYYY') || '-' || lpad(id::text, 6, '0'),
               amount_paid_cents = price_usd_cents
         WHERE status = 'paid' AND invoice_number IS NULL
        """
    )


def downgrade():
    op.drop_index("ix_plan_purchases_invoice_number", table_name="plan_purchases")
    for column in (
        "receipt_url",
        "payment_method",
        "customer_email",
        "customer_name",
        "currency",
        "amount_paid_cents",
        "invoice_number",
    ):
        op.drop_column("plan_purchases", column)
