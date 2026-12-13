"""Webhook pipeline + transactional event application (billing slice 8),
against a real Postgres with the fake provider. Tests commit for real, so each
test uses fresh orgs/ids.
"""

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

import api.routes.billing_webhooks as route_mod
import api.services.billing.events as events_mod
import api.tasks.billing_webhooks as task_mod
from api.db.db_client import DBClient
from api.db.models import OrganizationModel, PlanModel, PlanPriceModel
from api.services.billing.providers import base
from api.services.billing.providers.fake import FakeProvider

D = Decimal
T0 = datetime(2026, 12, 1, tzinfo=UTC)


@pytest.fixture
async def db(test_engine, monkeypatch):
    client = DBClient()
    for mod in (route_mod, events_mod, task_mod):
        monkeypatch.setattr(mod, "db_client", client)
    yield client
    await client.engine.dispose()


@pytest.fixture
def provider():
    p = FakeProvider(livemode=False)
    base.register_provider(p)
    yield p
    base._instances.pop(p.code, None)


@pytest.fixture
def enqueued(monkeypatch):
    calls = []

    async def fake_enqueue(event_id, attempts=0, defer_by=None):
        calls.append((event_id, attempts, defer_by))

    monkeypatch.setattr(route_mod, "enqueue_billing_webhook_event", fake_enqueue)
    monkeypatch.setattr(task_mod, "enqueue_billing_webhook_event", fake_enqueue)
    return calls


async def _setup(db, *, kind="pack", amount=1000, currency="USD", minutes=60):
    async with db.async_session() as s:
        org = OrganizationModel(provider_id=f"bwh-org-{uuid.uuid4().hex}")
        plan = PlanModel(
            name="P", minutes=minutes, validity_days=30, price_usd_cents=amount,
            kind="subscription" if kind.startswith("subscription") else "pack",
            interval="month" if kind.startswith("subscription") else "one_time",
        )
        s.add_all([org, plan])
        await s.flush()
        price = PlanPriceModel(plan_id=plan.id, currency=currency, amount_minor=amount)
        s.add(price)
        await s.flush()
        ids = org.id, plan.id, price.id
        await s.commit()
    return ids


async def _payment(db, org, plan, price, *, kind="pack", amount=1000, currency="USD"):
    p = await db.create_payment(
        org, provider="fake", livemode=False, kind=kind, plan_id=plan,
        plan_price_id=price, amount_minor=amount, currency=currency,
    )
    return p.id


def _body(event_id, events, *, livemode=False, type_="test"):
    for e in events:
        for k in ("occurred_at", "period_start", "period_end"):
            if isinstance(e.get(k), datetime):
                e[k] = e[k].isoformat()
        e.setdefault("occurred_at", T0.isoformat())
    return json.dumps(
        {"id": event_id, "type": type_, "livemode": livemode, "occurred_at": T0.isoformat(), "events": events}
    ).encode()


async def _store(db, events, *, event_id=None, livemode=False):
    event_id = event_id or f"evt_{uuid.uuid4().hex}"
    payload = json.loads(_body(event_id, events, livemode=livemode))
    return await db.insert_webhook_event_if_new(
        "fake", event_id, livemode=livemode, type="test", occurred_at=T0, payload=payload
    )


def _paid(order_id, amount=1000, **kw):
    return {"type": "payment.succeeded", "order_id": str(order_id), "amount_minor": amount,
            "tax_minor": 0, "currency": "USD", "provider_payment_id": f"pi_{uuid.uuid4().hex}", **kw}


async def _grants(db, org):
    return await db.execute_raw_query(
        "SELECT id, payment_id, amount, remaining, revoked_at FROM ledger_grants "
        "WHERE organization_id = :o ORDER BY id", {"o": org})


async def _event(db, row_id):
    return await db.get_webhook_event(row_id)


async def _exec(db, sql, params):
    async with db.async_session() as s:
        await s.execute(text(sql), params)
        await s.commit()


def _client():
    app = FastAPI()
    app.include_router(route_mod.router)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


# ------------------------------------------------------------------ tests
async def test_duplicate_delivery_grants_once(db, provider, enqueued):
    org, plan, price = await _setup(db)
    order = await _payment(db, org, plan, price)
    eid = f"evt_{uuid.uuid4().hex}"
    body = _body(eid, [_paid(order, provider_customer_id=None)])
    async with _client() as c:
        rs = await asyncio.gather(*[
            c.post("/billing/webhooks/fake", content=body, headers={"X-Fake-Signature": provider.sign(body)})
            for _ in range(5)
        ])
    assert [r.status_code for r in rs] == [200] * 5
    assert all(r.json() == {"received": True} for r in rs)
    assert len(enqueued) == 1  # one stored row, enqueued once
    row_id = enqueued[0][0]
    assert await task_mod.process_billing_webhook_event({}, row_id) == "processed"
    assert await task_mod.process_billing_webhook_event({}, row_id) == "processed"  # replay: no-op
    # a different event for the same payment (e.g. async_payment_succeeded)
    other = await _store(db, [_paid(order)])
    assert await events_mod.process_webhook_event(other) == "processed"
    grants = await _grants(db, org)
    assert len(grants) == 1 and grants[0]["amount"] == D("60.000")
    p = await db.get_payment(org, order)
    assert p.status == "succeeded" and p.paid_at is not None
    money = await db.execute_raw_query(
        "SELECT account, amount FROM ledger_entries e JOIN ledger_transactions t ON t.id = e.txn_id "
        "WHERE t.idempotency_key = :k ORDER BY account", {"k": f"pay:{order}"})
    assert {m["account"]: m["amount"] for m in money} == {"clearing": D("10.000"), "revenue": D("-10.000")}
    acct = await db.get_billing_account(org)
    assert acct.bound_at is not None


async def test_concurrent_processing_applies_once(db, provider):
    org, plan, price = await _setup(db)
    order = await _payment(db, org, plan, price)
    row_id = await _store(db, [_paid(order)])
    results = await asyncio.gather(*[events_mod.process_webhook_event(row_id) for _ in range(6)])
    assert "processed" in results and set(results) <= {"processed", "busy"}
    assert len(await _grants(db, org)) == 1
    assert (await db.get_billing_state(org))["available"] == D("60.000")


async def test_bad_signature_400_nothing_stored(db, provider, enqueued):
    eid = f"evt_{uuid.uuid4().hex}"
    body = _body(eid, [])
    async with _client() as c:
        r = await c.post("/billing/webhooks/fake", content=body, headers={"X-Fake-Signature": "bad"})
        r404 = await c.post("/billing/webhooks/nope", content=body)
    assert r.status_code == 400 and r.json()["detail"]["code"] == "invalid_signature"
    assert r404.status_code == 404
    assert await db.execute_raw_query(
        "SELECT id FROM provider_webhook_events WHERE event_id = :e", {"e": eid}) == []
    assert enqueued == []


async def test_crash_between_store_and_apply_then_sweep(db, provider, monkeypatch):
    org, plan, price = await _setup(db)
    order = await _payment(db, org, plan, price)

    async def broken_enqueue(*a, **k):
        raise ConnectionError("redis down")

    monkeypatch.setattr(route_mod, "enqueue_billing_webhook_event", broken_enqueue)
    eid = f"evt_{uuid.uuid4().hex}"
    body = _body(eid, [_paid(order)])
    async with _client() as c:
        r = await c.post("/billing/webhooks/fake", content=body, headers={"X-Fake-Signature": provider.sign(body)})
    assert r.status_code == 200
    row = (await db.execute_raw_query(
        "SELECT id, status FROM provider_webhook_events WHERE event_id = :e", {"e": eid}))[0]
    assert row["status"] == "pending" and await _grants(db, org) == []

    swept = []

    async def record(event_id, attempts=0, defer_by=None):
        swept.append((event_id, attempts))

    monkeypatch.setattr(task_mod, "enqueue_billing_webhook_event", record)
    await _exec(db, "UPDATE provider_webhook_events SET received_at = now() - interval '3 minutes' "
                "WHERE id = :i", {"i": row["id"]})
    await task_mod.sweep_billing_webhook_events({})
    assert (row["id"], 0) in swept
    assert await task_mod.process_billing_webhook_event({}, row["id"]) == "processed"
    assert len(await _grants(db, org)) == 1


async def test_crash_mid_apply_rolls_back_then_retry(db, provider, enqueued, monkeypatch):
    org, plan, price = await _setup(db)
    order = await _payment(db, org, plan, price)
    row_id = await _store(db, [_paid(order)])
    real_grant = db.grant_minutes

    async def boom(*a, **k):
        await real_grant(*a, **k)  # the grant is written, then we crash
        raise RuntimeError("worker died")

    monkeypatch.setattr(db, "grant_minutes", boom)
    assert await task_mod.process_billing_webhook_event({}, row_id) == "retry"
    ev = await _event(db, row_id)
    assert ev.status == "pending" and ev.attempts == 1 and "worker died" in ev.last_error
    assert enqueued == [(row_id, 1, 30)]
    assert (await db.get_payment(org, order)).status == "pending"
    assert await _grants(db, org) == []
    assert await db.execute_raw_query(
        "SELECT id FROM ledger_transactions WHERE idempotency_key = :k", {"k": f"pay:{order}"}) == []

    monkeypatch.setattr(db, "grant_minutes", real_grant)
    assert await task_mod.process_billing_webhook_event({}, row_id) == "processed"
    assert len(await _grants(db, org)) == 1
    assert (await db.get_payment(org, order)).status == "succeeded"


async def test_retries_exhausted_marks_failed(db, provider, enqueued):
    row_id = await _store(db, [_paid(uuid.uuid4())])  # unknown order -> LookupError
    for _ in range(task_mod.MAX_ATTEMPTS - 1):
        assert await task_mod.process_billing_webhook_event({}, row_id) == "retry"
    assert await task_mod.process_billing_webhook_event({}, row_id) == "failed"
    ev = await _event(db, row_id)
    assert ev.status == "failed" and ev.attempts == task_mod.MAX_ATTEMPTS
    assert [d for _, _, d in enqueued] == list(task_mod.RETRY_DELAYS)
    await _exec(db, "DELETE FROM provider_webhook_events WHERE id = :i", {"i": row_id})  # keep shared DB clean


async def test_out_of_order_subscription_events(db, provider):
    org, plan, price = await _setup(db, kind="subscription_initial", amount=2000, minutes=100)
    order = await _payment(db, org, plan, price, kind="subscription_initial", amount=2000)
    sub_id = f"sub_{uuid.uuid4().hex}"
    in1, in2 = f"in1_{sub_id}", f"in2_{sub_id}"
    t1, t2, t3, t4 = (T0 + timedelta(hours=h) for h in (1, 2, 3, 4))

    def renewed(inv, at, start):
        return {"type": "subscription.renewed", "provider_subscription_id": sub_id,
                "provider_invoice_id": inv, "amount_minor": 2000, "tax_minor": 0, "currency": "USD",
                "occurred_at": at, "period_start": start, "period_end": start + timedelta(days=30)}

    # invoice.paid (with order id) before checkout.completed's subscription.updated
    first = await _store(db, [{**renewed(in1, t1, T0), "order_id": str(order)}])
    assert await events_mod.process_webhook_event(first) == "processed"
    linked = await _store(db, [{"type": "subscription.updated", "provider_subscription_id": sub_id,
                                "order_id": str(order), "status": "active", "occurred_at": T0}])
    assert await events_mod.process_webhook_event(linked) == "processed"
    sub = await db.get_subscription_by_provider_id(sub_id)
    assert sub.status == "active" and sub.last_event_at == t1  # older update ignored
    p = await db.get_payment(org, order)
    assert p.status == "succeeded" and p.subscription_id == sub.id and p.provider_invoice_id == in1

    # cancel (t4) lands before the t2 renewal and a t3 update
    cancel = await _store(db, [{"type": "subscription.canceled", "provider_subscription_id": sub_id, "occurred_at": t4}])
    assert await events_mod.process_webhook_event(cancel) == "processed"
    late = await _store(db, [renewed(in2, t2, T0 + timedelta(days=30))])
    assert await events_mod.process_webhook_event(late) == "processed"
    stale_upd = await _store(db, [{"type": "subscription.updated", "provider_subscription_id": sub_id,
                                   "status": "active", "occurred_at": t3}])
    assert await events_mod.process_webhook_event(stale_upd) == "processed"

    sub = await db.get_subscription_by_provider_id(sub_id)
    assert sub.status == "canceled" and sub.last_event_at == t4
    grants = await _grants(db, org)
    assert len(grants) == 2  # both invoices paid out, once each
    renewal = await db.get_payment_by_provider_ref("fake", invoice_id=in2)
    assert renewal.kind == "subscription_renewal" and renewal.status == "succeeded"
    # redelivery of the late renewal under a new event id: no second grant
    again = await _store(db, [renewed(in2, t2, T0 + timedelta(days=30))])
    await events_mod.process_webhook_event(again)
    assert len(await _grants(db, org)) == 2


async def test_refund_reverses_the_right_lot(db, provider):
    org, plan, price = await _setup(db, amount=1000, minutes=60)
    a = await _payment(db, org, plan, price)
    b = await _payment(db, org, plan, price)
    for order in (a, b):
        await events_mod.process_webhook_event(await _store(db, [_paid(order, provider_payment_id=f"pi_{order}")]))
    assert (await db.get_billing_state(org))["available"] == D("120.000")

    partial = {"type": "refund.succeeded", "provider_payment_id": f"pi_{a}", "provider_refund_id": f"re_a_{a}",
               "amount_minor": 400, "currency": "USD"}
    await events_mod.process_webhook_event(await _store(db, [partial]))
    full = {"type": "refund.succeeded", "provider_payment_id": f"pi_{b}", "provider_refund_id": f"re_b_{b}",
            "amount_minor": 1000, "currency": "USD"}
    await events_mod.process_webhook_event(await _store(db, [full]))
    await events_mod.process_webhook_event(await _store(db, [full]))  # same refund, new event id

    lots = {g["payment_id"]: g for g in await _grants(db, org)}
    assert lots[b]["remaining"] == 0 and lots[b]["revoked_at"] is not None
    # partial refund (400 of 1000) revokes the same share of the lot: 24 of 60
    assert lots[a]["remaining"] == D("36.000") and lots[a]["revoked_at"] is None
    pa, pb = await db.get_payment(org, a), await db.get_payment(org, b)
    assert (pa.status, pa.refunded_minor) == ("succeeded", 400)
    assert (pb.status, pb.refunded_minor) == ("refunded", 1000)
    assert (await db.get_billing_state(org))["available"] == D("36.000")
    clearing = await db.execute_raw_query(
        "SELECT COALESCE(SUM(amount), 0) AS s FROM ledger_entries WHERE organization_id = :o "
        "AND account = 'clearing' AND unit = 'USD'", {"o": org})
    assert clearing[0]["s"] == D("6.000")  # 20.00 received - 4.00 - 10.00 refunded
    unbalanced = await db.execute_raw_query(
        "SELECT txn_id FROM ledger_entries WHERE organization_id = :o GROUP BY txn_id, unit "
        "HAVING SUM(amount) <> 0", {"o": org})
    assert unbalanced == []


async def test_amount_mismatch_needs_review_no_grant(db, provider):
    org, plan, price = await _setup(db)
    order = await _payment(db, org, plan, price)
    await events_mod.process_webhook_event(await _store(db, [_paid(order, amount=1)]))
    assert (await db.get_payment(org, order)).status == "needs_review"
    assert await _grants(db, org) == []


async def _outbox_types(db, org):
    rows = await db.execute_raw_query(
        "SELECT event_type FROM outbox_events WHERE organization_id = :o ORDER BY id", {"o": org})
    return [r["event_type"] for r in rows]


async def test_payment_succeeded_outbox_only_when_payment_succeeded(db, provider):
    org, plan, price = await _setup(db)
    ok = await _payment(db, org, plan, price)
    await events_mod.process_webhook_event(await _store(db, [_paid(ok)]))
    assert await _outbox_types(db, org) == ["payment.succeeded"]

    org2, plan2, price2 = await _setup(db)
    bad = await _payment(db, org2, plan2, price2)
    await events_mod.process_webhook_event(await _store(db, [_paid(bad, amount=1)]))
    assert (await db.get_payment(org2, bad)).status == "needs_review"
    assert await _outbox_types(db, org2) == []  # mismatch: no grant, no event


async def test_test_event_on_live_adapter_ignored(db):
    live = FakeProvider(livemode=True)
    base.register_provider(live)
    try:
        org, plan, price = await _setup(db)
        order = await _payment(db, org, plan, price)
        row_id = await _store(db, [_paid(order)], livemode=False)
        assert await events_mod.process_webhook_event(row_id) == "ignored"
        assert await _grants(db, org) == []
    finally:
        base._instances.pop(live.code, None)


async def test_region_flag_on_foreign_card(db, provider):
    provider.code = "stripe"  # rule 2 is Stripe-only
    base.register_provider(provider)
    try:
        org, plan, price = await _setup(db, currency="EUR")
        await db.update_billing_account(org, currency="EUR", country="DE")
        p = await db.create_payment(org, provider="stripe", livemode=False, kind="pack", plan_id=plan,
                                    plan_price_id=price, amount_minor=1000, currency="EUR")
        ev = _paid(p.id, currency="EUR", payment_method={"provider_pm_id": "pm_1", "country": "IN"})
        payload = json.loads(_body("x", [ev]))
        row_id = await db.insert_webhook_event_if_new(
            "stripe", f"evt_{uuid.uuid4().hex}", livemode=False, type="t", occurred_at=T0, payload=payload)
        await _exec(db,  # regions: EUR for DE, INR for IN
            "INSERT INTO plan_settings (key, value) VALUES ('billing.regions', :v) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
            {"v": json.dumps({"INR": ["IN"], "EUR": ["DE"]})})
        assert await events_mod.process_webhook_event(row_id) == "processed"
        acct = await db.get_billing_account(org)
        assert acct.region_flag is True and acct.bound_at is not None
    finally:
        base._instances.pop("stripe", None)


async def test_second_live_subscription_needs_review(db, provider):
    org, plan, price = await _setup(db, kind="subscription_initial", amount=2000, minutes=100)

    async def checkout(sub_id):
        order = await _payment(db, org, plan, price, kind="subscription_initial", amount=2000)
        ev = {"type": "subscription.renewed", "order_id": str(order), "provider_subscription_id": sub_id,
              "provider_invoice_id": f"in_{sub_id}", "amount_minor": 2000, "tax_minor": 0, "currency": "USD",
              "period_end": T0 + timedelta(days=30)}
        assert await events_mod.process_webhook_event(await _store(db, [ev])) == "processed"
        return order

    first = await checkout(f"sub_{uuid.uuid4().hex}")
    second = await checkout(f"sub_{uuid.uuid4().hex}")
    assert (await db.get_payment(org, first)).status == "succeeded"
    p2 = await db.get_payment(org, second)
    assert p2.status == "needs_review" and p2.failure_code.startswith("second_subscription:")
    assert len(await _grants(db, org)) == 1


# ---- review findings (Opus review of slice 8)
async def test_race_checkout_completed_and_invoice_paid(db, provider):
    """Stripe sends checkout.session.completed and invoice.paid together."""
    bad = 0
    for _ in range(5):
        org, plan, price = await _setup(db, kind="subscription_initial", amount=2000, minutes=100)
        order = await _payment(db, org, plan, price, kind="subscription_initial", amount=2000)
        sub_id = f"sub_{uuid.uuid4().hex}"
        upd = await _store(db, [{"type": "subscription.updated", "provider_subscription_id": sub_id,
                                 "order_id": str(order), "status": "active", "occurred_at": T0}])
        ren = await _store(db, [{"type": "subscription.renewed", "order_id": str(order),
                                 "provider_subscription_id": sub_id, "provider_invoice_id": f"in_{sub_id}",
                                 "amount_minor": 2000, "tax_minor": 0, "currency": "USD", "occurred_at": T0,
                                 "period_end": T0 + timedelta(days=30)}])
        res = await asyncio.gather(events_mod.process_webhook_event(upd), events_mod.process_webhook_event(ren),
                                   return_exceptions=True)
        p = await db.get_payment(org, order)
        g = await _grants(db, org)
        if p.status != "succeeded" or len(g) != 1 or any(isinstance(x, Exception) for x in res):
            bad += 1
    assert bad == 0, f"{bad}/5 runs lost the paid initial invoice"


async def test_succeeded_then_second_event_without_tax(db, provider):
    org, plan, price = await _setup(db)
    order = await _payment(db, org, plan, price)
    await events_mod.process_webhook_event(await _store(db, [_paid(order, tax_minor=0)]))
    # e.g. invoice.paid for a top-up carrying a different total
    await events_mod.process_webhook_event(await _store(db, [_paid(order, amount=999)]))
    p = await db.get_payment(org, order)
    assert p.status == "succeeded", (p.status, p.failure_code)
    assert len(await _grants(db, org)) == 1


async def test_setup_checkout_finished_by_payment_method_saved(db, provider):
    org, _, _ = await _setup(db)
    p = await db.create_payment(org, provider="fake", livemode=False, kind="setup", amount_minor=0, currency="USD")
    ev = {"type": "payment_method.saved", "order_id": str(p.id),
          "payment_method": {"provider_pm_id": f"pm_{uuid.uuid4().hex}", "type": "card", "last4": "4242",
                             "default": True}}
    assert await events_mod.process_webhook_event(await _store(db, [ev])) == "processed"
    p = await db.get_payment(org, p.id)
    assert p.status == "succeeded" and await _grants(db, org) == []
    acct = await db.get_billing_account(org)
    assert acct.default_payment_method_id is not None


async def test_refund_currency_mismatch_needs_review(db, provider):
    org, plan, price = await _setup(db)
    order = await _payment(db, org, plan, price)
    await events_mod.process_webhook_event(await _store(db, [_paid(order, provider_payment_id=f"pi_{order}")]))
    ev = {"type": "refund.succeeded", "provider_payment_id": f"pi_{order}", "provider_refund_id": f"re_{order}",
          "amount_minor": 1000, "currency": "EUR"}
    await events_mod.process_webhook_event(await _store(db, [ev]))
    p = await db.get_payment(org, order)
    assert (p.status, p.refunded_minor) == ("needs_review", 0)
    assert (await _grants(db, org))[0]["remaining"] == D("60.000")


async def test_unknown_subscription_status_ignored(db, provider):
    org, plan, price = await _setup(db, kind="subscription_initial", amount=2000)
    order = await _payment(db, org, plan, price, kind="subscription_initial", amount=2000)
    sub_id = f"sub_{uuid.uuid4().hex}"
    ev = {"type": "subscription.updated", "provider_subscription_id": sub_id, "order_id": str(order),
          "status": "paused_by_magic"}
    assert await events_mod.process_webhook_event(await _store(db, [ev])) == "processed"
    assert (await db.get_subscription_by_provider_id(sub_id)).status == "incomplete"


async def test_oversized_body_413(db, provider, enqueued):
    big = b"x" * (route_mod.MAX_BODY_BYTES + 1)
    async with _client() as c:
        r = await c.post("/billing/webhooks/fake", content=big, headers={"X-Fake-Signature": provider.sign(big)})
    assert r.status_code == 413 and enqueued == []


async def test_newer_renewal_after_cancel_stays_canceled_but_grants(db, provider):
    org, plan, price = await _setup(db, kind="subscription_initial", amount=2000, minutes=100)
    order = await _payment(db, org, plan, price, kind="subscription_initial", amount=2000)
    sub_id = f"sub_{uuid.uuid4().hex}"

    def renewed(inv, at, **kw):
        return {"type": "subscription.renewed", "provider_subscription_id": sub_id, "provider_invoice_id": inv,
                "amount_minor": 2000, "tax_minor": 0, "currency": "USD", "occurred_at": at,
                "period_end": at + timedelta(days=30), **kw}

    await events_mod.process_webhook_event(await _store(db, [renewed(f"a_{sub_id}", T0, order_id=str(order))]))
    await events_mod.process_webhook_event(await _store(db, [
        {"type": "subscription.canceled", "provider_subscription_id": sub_id, "occurred_at": T0 + timedelta(hours=1)}]))
    await events_mod.process_webhook_event(await _store(db, [renewed(f"b_{sub_id}", T0 + timedelta(hours=2))]))
    assert (await db.get_subscription_by_provider_id(sub_id)).status == "canceled"
    assert len(await _grants(db, org)) == 2
    assert (await db.get_payment_by_provider_ref("fake", invoice_id=f"b_{sub_id}")).status == "succeeded"


async def test_razorpay_payment_gets_sequential_invoice_number_and_upi_summary(db, provider):
    provider.code = "razorpay"
    base.register_provider(provider)
    try:
        org, plan, price = await _setup(db, currency="INR", amount=49900)
        nums = []
        for _ in range(2):
            p = await db.create_payment(org, provider="razorpay", livemode=False, kind="pack", plan_id=plan,
                                        plan_price_id=price, amount_minor=49900, currency="INR")
            ev = _paid(p.id, amount=49900, currency="INR", payment_method={"type": "upi"})
            event_id = f"evt_{uuid.uuid4().hex}"
            row = await db.insert_webhook_event_if_new(
                "razorpay", event_id, livemode=False, type="t", occurred_at=T0,
                payload=json.loads(_body(event_id, [ev])))
            assert await events_mod.process_webhook_event(row) == "processed"
            done = await db.get_payment(org, p.id)
            assert done.status == "succeeded" and done.payment_method_summary == "upi"
            nums.append(done.invoice_number)
        a, b = (int(n.rsplit("-", 1)[1]) for n in nums)
        assert nums[0].startswith("INV-IN-") and b == a + 1
    finally:
        base._instances.pop("razorpay", None)
