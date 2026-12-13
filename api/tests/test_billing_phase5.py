"""Phase 5: Stripe method config, multi-currency finance, per-entity invoice seller."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

from api.services.billing import invoices
from api.services.plans import finance
from api.tests.test_billing_stripe import CS, PAY, PLAN, PRICE, SUBPLAN, URLS, make


async def test_default_checkout_uses_dynamic_methods_and_card_only_off_session():
    p, calls = make({**CS, "POST /prices": {"id": "price_1"}})
    await p.create_checkout(payment=PAY, plan=PLAN, plan_price=PRICE, customer_id="cus_1", return_urls=URLS)
    b = calls[1].body
    assert not [k for k in b if k.startswith("payment_method_types")]
    assert b["payment_method_options[card][setup_future_usage]"] == "off_session"
    assert not [k for k in b if "paypal" in k or "revolut" in k]


async def test_methods_are_config_driven_per_mode():
    p, calls = make({**CS, "POST /prices": {"id": "price_1"}})
    p._methods = {"payment": ["card", "paypal", "revolut_pay"], "subscription": ["card", "revolut_pay"]}
    await p.create_checkout(payment=PAY, plan=PLAN, plan_price=PRICE, customer_id="cus_1", return_urls=URLS)
    await p.create_subscription_checkout(
        payment=PAY, plan=SUBPLAN, plan_price=PRICE, customer_id="cus_1", return_urls=URLS
    )
    pack = [v for k, v in calls[1].body.items() if k.startswith("payment_method_types")]
    sub = [v for k, v in calls[-1].body.items() if k.startswith("payment_method_types")]
    assert pack == ["card", "paypal", "revolut_pay"]
    assert sub == ["card", "revolut_pay"]  # no PayPal until Stripe approves recurring
    # setup mode is never forced
    assert "payment_method_types[0]" not in p._checkout_base("setup", PAY, "cus_1", URLS)


def test_invoice_seller_block_follows_the_entity():
    with patch.object(invoices, "INVOICE_IN_COMPANY_NAME", "42Voice India Pvt"), patch.object(
        invoices, "INVOICE_IN_COMPANY_GSTIN", "29ABCDE1234F1Z5"
    ):
        s = invoices.seller_block("razorpay")
        assert s["name"] == "42Voice India Pvt" and s["tax_id_label"] == "GSTIN"
        assert invoices.seller_block("stripe")["name"] == invoices.INVOICE_COMPANY_NAME


async def test_finance_revenue_per_currency_and_usd_total():
    now = datetime(2026, 11, 27, tzinfo=UTC)
    sales = [
        dict(organization_id=1, plan_name="A", amount_cents=1000, currency="USD", paid_at=datetime(2026, 11, 2, tzinfo=UTC)),
        dict(organization_id=1, plan_name="A", amount_cents=50000, currency="INR", paid_at=datetime(2026, 11, 3, tzinfo=UTC)),
        dict(organization_id=1, plan_name="A", amount_cents=1000, currency="EUR", paid_at=datetime(2026, 11, 4, tzinfo=UTC)),
    ]

    async def runs(since):
        return
        yield

    with patch.object(finance, "db_client") as dbc:
        dbc.list_provider_rates = AsyncMock(return_value=[])
        dbc.get_billing_setting = AsyncMock(return_value={"INR": 0.012})  # EUR has no rate
        dbc.finance_sales = AsyncMock(return_value=sales)
        dbc.finance_runs = runs
        dbc.finance_minutes = AsyncMock(return_value={"sold": 0, "used": 0, "unused": 0})
        dbc.finance_organization_names = AsyncMock(return_value={})
        dbc.finance_recent_purchases = AsyncMock(return_value=[])
        out = await finance.finance_summary(3, now=now)

    by = {r["currency"]: r for r in out["revenue_by_currency"]}
    assert by["INR"]["revenue"] == 500.0 and by["INR"]["revenue_usd"] == 6.0
    assert by["USD"]["revenue_usd"] == 10.0
    assert by["EUR"]["revenue"] == 10.0 and by["EUR"]["rate_to_usd"] is None
    assert out["totals"]["revenue"] == 16.0  # EUR left out of the total, flagged
    assert out["unconverted_currencies"] == ["EUR"]


async def test_finance_sales_includes_payments_net_of_refunds(test_engine):
    import uuid

    from api.db import db_client
    from api.db.models import OrganizationModel, PaymentModel

    async with db_client.async_session() as s:
        org = OrganizationModel(provider_id=f"p5-{uuid.uuid4().hex}")
        s.add(org)
        await s.flush()
        s.add(PaymentModel(organization_id=org.id, provider="razorpay", livemode=False, kind="pack",
                           amount_minor=49900, currency="INR", status="succeeded", refunded_minor=9900,
                           paid_at=datetime.now(UTC)))
        org_id = org.id
        await s.commit()
    rows = [r for r in await db_client.finance_sales(datetime(2020, 1, 1, tzinfo=UTC)) if r["organization_id"] == org_id]
    assert [(r["currency"], r["amount_cents"]) for r in rows] == [("INR", 40000)]
