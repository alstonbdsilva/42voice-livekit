"""Give every plan without prices its existing USD price.

`plan_prices` was created empty in v42_018, so plans from before it never
appeared on the billing page. Other currencies are set in the plan editor.

Revision ID: v42_023
Revises: v42_022
"""

from alembic import op

revision = "v42_023"
down_revision = "v42_022"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        """
        INSERT INTO plan_prices (plan_id, currency, amount_minor)
        SELECT p.id, 'USD', p.price_usd_cents FROM plans p
        WHERE p.price_usd_cents > 0
          AND NOT EXISTS (SELECT 1 FROM plan_prices pp WHERE pp.plan_id = p.id)
        """
    )


def downgrade():
    # Data only: seeded rows may be referenced by payments, so they stay.
    pass
