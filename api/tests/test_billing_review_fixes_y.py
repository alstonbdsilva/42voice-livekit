"""Review fixes Y: duplicate subscription handling, admin clear-review money,
Razorpay error redaction."""

import uuid
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import text

from api.services.billing.providers import razorpay as rzp
from api.tests import test_billing_routes as rt
from api.tests import test_billing_webhooks as wh
from api.tests.test_billing_routes import _dev_country, _ledger_on, _no_redis, _org, _plan, stripe  # noqa: F401
from api.tests.test_billing_routes import db as route_db  # noqa: F401
from api.tests.test_billing_webhooks import db, provider  # noqa: F401


# ------------------------------------------------- 1a: pending sub checkout
async def test_second_subscription_checkout_refused_while_first_open(route_db, stripe):
    org, admin, _ = await _org(route_db)
    _, prices = await _plan(route_db, kind="subscription")
    async with rt._client(admin) as c:
        assert (await c.post("/billing/checkout", json={"plan_price_id": prices["USD"]})).status_code == 200
        r = await c.post("/billing/checkout", json={"plan_price_id": prices["USD"]})
        assert (r.status_code, r.json()["detail"]["code"]) == (409, "subscription_checkout_pending")
        # a session older than its 24h lifetime no longer blocks
        async with route_db.async_session() as s:
            await s.execute(
                text("UPDATE payments SET created_at = now() - interval '25 hours' WHERE organization_id = :o"),
                {"o": org},
            )
            await s.commit()
        assert (await c.post("/billing/checkout", json={"plan_price_id": prices["USD"]})).status_code == 200


# ------------------------------------------- 1b: duplicate cancelled/renewals
async def _dup_setup(db):
    org, plan, price = await wh._setup(db, kind="subscription_initial", amount=2000, minutes=100)

    async def checkout(sub_id):
        order = await wh._payment(db, org, plan, price, kind="subscription_initial", amount=2000)
        ev = {"type": "subscription.renewed", "order_id": str(order), "provider_subscription_id": sub_id,
              "provider_invoice_id": f"in_{sub_id}", "amount_minor": 2000, "tax_minor": 0,
              "currency": "USD", "period_end": wh.T0 + timedelta(days=30)}
        assert await wh.events_mod.process_webhook_event(await wh._store(db, [ev])) == "processed"
        return order

    return org, checkout


async def test_duplicate_subscription_cancelled_and_renewals_do_not_raise(db, provider):
    org, checkout = await _dup_setup(db)
    sub1, sub2 = f"sub_{uuid.uuid4().hex}", f"sub_{uuid.uuid4().hex}"
    await checkout(sub1)
    second = await checkout(sub2)
    assert ("cancel_subscription_now", sub2) in provider.calls
    assert ("cancel_subscription_now", sub1) not in provider.calls
    p2 = await db.get_payment(org, second)
    assert (p2.status, p2.failure_code) == ("needs_review", f"second_subscription:{sub2}")

    inv, cust = f"in_{uuid.uuid4().hex}", f"cus_{uuid.uuid4().hex}"
    await db.update_billing_account(org, provider_customer_id=cust)
    ev = {"type": "subscription.renewed", "provider_subscription_id": sub2, "provider_invoice_id": inv,
          "provider_payment_id": inv + "p", "provider_customer_id": cust, "amount_minor": 2000,
          "tax_minor": 0, "currency": "USD"}
    assert await wh.events_mod.process_webhook_event(await wh._store(db, [ev])) == "processed"
    rows = await db.execute_raw_query(
        "SELECT status FROM payments WHERE provider_invoice_id = :i", {"i": inv})
    assert [r["status"] for r in rows] == ["needs_review"]
    assert len(await wh._grants(db, org)) == 1


async def test_duplicate_cancel_failure_marks_payment(db, provider):
    org, checkout = await _dup_setup(db)
    await checkout(f"sub_{uuid.uuid4().hex}")

    async def boom(_sid):
        raise RuntimeError("gateway down")

    provider.cancel_subscription_now = boom
    sub2 = f"sub_{uuid.uuid4().hex}"
    second = await checkout(sub2)
    p2 = await db.get_payment(org, second)
    assert (p2.status, p2.failure_code) == ("needs_review", f"second_subscription_cancel_failed:{sub2}")


# ------------------------------------------------ 2: clear-review succeeded
async def test_clear_review_succeeded_posts_money_and_grants_once(db, provider):
    org, plan, price = await wh._setup(db)
    order = await wh._payment(db, org, plan, price)
    await wh.events_mod.process_webhook_event(await wh._store(db, [wh._paid(order, amount=1)]))
    assert (await db.get_payment(org, order)).status == "needs_review"
    assert await wh._grants(db, org) == []

    assert await db.settle_needs_review_payment(str(order)) == "succeeded"
    p = await db.get_payment(org, order)
    assert (p.status, p.failure_code) == ("succeeded", None)
    assert len(await wh._grants(db, org)) == 1
    txns = await db.execute_raw_query(
        "SELECT idempotency_key FROM ledger_transactions WHERE organization_id = :o", {"o": org})
    assert {f"pay:{order}", f"grant:payment:{order}"} <= {r["idempotency_key"] for r in txns}

    assert await db.settle_needs_review_payment(str(order)) is None  # no longer needs_review
    await wh.events_mod.process_webhook_event(await wh._store(db, [wh._paid(order)]))
    assert len(await wh._grants(db, org)) == 1


# ------------------------------------------------ 4: razorpay error redaction
async def test_razorpay_error_has_no_raw_body():
    def handler(req):
        return httpx.Response(400, json={"error": {"code": "BAD_REQUEST_ERROR", "description": "bad amount"},
                                         "customer": {"email": "a@b.test", "contact": "999"}})

    prov = rzp.RazorpayProvider("rzp_test_abc", "sekret", "wh", transport=httpx.MockTransport(handler))
    with pytest.raises(rzp.RazorpayError) as e:
        await prov._post("/v1/x", {})
    msg = str(e.value)
    assert "400" in msg and "BAD_REQUEST_ERROR" in msg and "bad amount" in msg
    assert "a@b.test" not in msg and "999" not in msg

    prov = rzp.RazorpayProvider(
        "rzp_test_abc", "sekret", "wh",
        transport=httpx.MockTransport(lambda r: httpx.Response(502, text="<html>secret</html>")),
    )
    with pytest.raises(rzp.RazorpayError) as e:
        await prov._post("/v1/x", {})
    assert "secret" not in str(e.value) and "502" in str(e.value)
