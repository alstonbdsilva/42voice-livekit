"""DB-backed tests for BillingClient (billing slice 3)."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.exc import IntegrityError

from api.db.models import PlanModel, PlanPriceModel


async def _org(db, tag):
    user, _ = await db.get_or_create_user_by_provider_id(f"u-{tag}-{uuid.uuid4().hex[:8]}")
    org, _ = await db.get_or_create_organization_by_provider_id(
        f"o-{tag}-{uuid.uuid4().hex[:8]}", user.id
    )
    return org.id


async def _plan(db, name="Pack", kind="pack", interval="one_time"):
    async with db.async_session() as s:
        plan = PlanModel(
            name=name, minutes=100, price_usd_cents=1000, kind=kind, interval=interval
        )
        s.add(plan)
        await s.flush()
        return plan.id


async def _payment(db, org, **kw):
    base = dict(provider="stripe", livemode=False, kind="pack", amount_minor=1000, currency="USD")
    return await db.create_payment(org, **{**base, **kw})


@pytest.mark.asyncio
async def test_account_lazy_create_and_update(db_session):
    org = await _org(db_session, "acct")
    assert await db_session.get_billing_account(org) is None
    acct = await db_session.update_billing_account(org, country="GB", currency="GBP")
    assert (acct.country, acct.currency, acct.status) == ("GB", "GBP", "trialing")
    acct = await db_session.update_billing_account(org, billing_name="Acme")
    assert acct.country == "GB" and acct.billing_name == "Acme"
    with pytest.raises(ValueError):
        await db_session.update_billing_account(org, created_at=None)


@pytest.mark.asyncio
async def test_price_edit_deactivates_and_inserts(db_session):
    plan = await _plan(db_session)
    await db_session.set_plan_prices(
        plan, [{"currency": "usd", "amount_minor": 1000}, {"currency": "INR", "amount_minor": 80000}]
    )
    old_usd = await db_session.get_active_plan_price(plan, "USD")

    # USD changes, INR unchanged
    active = await db_session.set_plan_prices(
        plan, [{"currency": "USD", "amount_minor": 1200}, {"currency": "INR", "amount_minor": 80000}]
    )
    by_cur = {p.currency: p for p in active}
    assert by_cur["USD"].amount_minor == 1200 and by_cur["USD"].id != old_usd.id
    old = await db_session.get_plan_price(old_usd.id)
    assert old.active is False and old.amount_minor == 1000  # immutable history kept

    # dropping INR deactivates it
    active = await db_session.set_plan_prices(plan, [{"currency": "USD", "amount_minor": 1200}])
    assert [p.currency for p in active] == ["USD"]
    assert await db_session.get_active_plan_price(plan, "INR") is None


@pytest.mark.asyncio
async def test_one_active_price_per_plan_currency_enforced(db_session):
    plan = await _plan(db_session)
    async with db_session.async_session() as s:
        s.add(PlanPriceModel(plan_id=plan, currency="USD", amount_minor=1, active=True))
        s.add(PlanPriceModel(plan_id=plan, currency="USD", amount_minor=2, active=False))
        await s.flush()  # inactive duplicates are fine
        with pytest.raises(IntegrityError):
            async with s.begin_nested():  # savepoint, so the session stays usable
                s.add(PlanPriceModel(plan_id=plan, currency="USD", amount_minor=3, active=True))
                await s.flush()


@pytest.mark.asyncio
async def test_price_lookup_by_currency(db_session):
    p1 = await _plan(db_session, "A")
    p2 = await _plan(db_session, "B")
    await db_session.set_plan_prices(
        p1, [{"currency": "USD", "amount_minor": 1000}, {"currency": "INR", "amount_minor": 80000}]
    )
    await db_session.set_plan_prices(p2, [{"currency": "USD", "amount_minor": 2000}])

    def mine(rows):
        return {(plan.id, price.currency): price.amount_minor for plan, price in rows if plan.id in (p1, p2)}

    assert mine(await db_session.list_active_plan_prices("inr")) == {(p1, "INR"): 80000}
    assert mine(await db_session.list_active_plan_prices("USD")) == {
        (p1, "USD"): 1000,
        (p2, "USD"): 2000,
    }
    assert mine(await db_session.list_active_plan_prices("EUR")) == {}
    assert len(mine(await db_session.list_active_plan_prices())) == 3
    assert mine(await db_session.list_active_plan_prices(plan_id=p2)) == {(p2, "USD"): 2000}


@pytest.mark.asyncio
async def test_payments_org_scoping_and_uniques(db_session):
    a, b = await _org(db_session, "pa"), await _org(db_session, "pb")
    pay = await _payment(db_session, a, provider_payment_id="pi_1", provider_checkout_id="cs_1")

    assert (await db_session.get_payment(a, pay.id)).id == pay.id
    assert await db_session.get_payment(b, pay.id) is None
    assert await db_session.update_payment(b, pay.id, status="succeeded") is None
    assert (await db_session.get_payment(a, pay.id)).status == "pending"
    assert (await db_session.update_payment(a, pay.id, status="succeeded")).status == "succeeded"

    assert [p.id for p in await db_session.list_payments(a)] == [pay.id]
    assert await db_session.list_payments(b) == []

    found = await db_session.get_payment_by_provider_ref("stripe", checkout_id="cs_1")
    assert found.id == pay.id
    assert await db_session.get_payment_by_provider_ref("razorpay", checkout_id="cs_1") is None

    with pytest.raises(IntegrityError):  # (provider, provider_payment_id) unique
        await _payment(db_session, b, provider_payment_id="pi_1")


@pytest.mark.asyncio
async def test_one_live_subscription_per_org(db_session):
    a, b = await _org(db_session, "sa"), await _org(db_session, "sb")
    plan = await _plan(db_session, "Sub", "subscription", "month")
    await db_session.set_plan_prices(plan, [{"currency": "USD", "amount_minor": 5000}])
    price = await db_session.get_active_plan_price(plan, "USD")
    common = dict(plan_id=plan, plan_price_id=price.id, provider="stripe", livemode=False)

    s1 = await db_session.upsert_subscription(a, "sub_1", status="active", **common)
    assert (await db_session.get_live_subscription(a)).id == s1.id
    assert await db_session.get_live_subscription(b) is None

    # upsert same provider id updates in place
    s1b = await db_session.upsert_subscription(a, "sub_1", status="past_due")
    assert s1b.id == s1.id and s1b.status == "past_due"

    # another org cannot take over the provider id
    with pytest.raises(ValueError):
        await db_session.upsert_subscription(b, "sub_1", status="active", **common)

    # other org can have its own live one; a canceled one doesn't count
    await db_session.upsert_subscription(b, "sub_2", status="active", **common)
    await db_session.update_subscription(a, s1.id, status="canceled")
    assert await db_session.get_live_subscription(a) is None
    assert (await db_session.get_latest_subscription(a)).id == s1.id
    await db_session.upsert_subscription(a, "sub_3", status="active", **common)

    with pytest.raises(IntegrityError):  # second live subscription for org a
        await db_session.upsert_subscription(a, "sub_4", status="active", **common)


@pytest.mark.asyncio
async def test_payment_methods_scoping_default_detach(db_session):
    a, b = await _org(db_session, "ma"), await _org(db_session, "mb")
    pm_a = await db_session.upsert_payment_method(
        a, "stripe", "pm_1", livemode=False, type="card", last4="4242"
    )
    pm_a = await db_session.upsert_payment_method(a, "stripe", "pm_1", brand="visa")
    assert pm_a.last4 == "4242" and pm_a.brand == "visa"

    assert await db_session.get_payment_method(b, pm_a.id) is None
    assert await db_session.list_payment_methods(b) == []
    with pytest.raises(ValueError):
        await db_session.upsert_payment_method(b, "stripe", "pm_1", livemode=False, type="card")

    assert await db_session.set_default_payment_method(b, pm_a.id) is False
    assert await db_session.set_default_payment_method(a, pm_a.id) is True
    assert (await db_session.get_billing_account(a)).default_payment_method_id == pm_a.id

    assert await db_session.detach_payment_method(b, pm_a.id) is False
    assert await db_session.detach_payment_method(a, pm_a.id) is True
    assert (await db_session.get_billing_account(a)).default_payment_method_id is None
    assert await db_session.list_payment_methods(a) == []
    assert len(await db_session.list_payment_methods(a, include_detached=True)) == 1
    assert await db_session.set_default_payment_method(a, pm_a.id) is False  # detached


@pytest.mark.asyncio
async def test_trial_grants_unique_and_abuse_counts(db_session):
    a, b = await _org(db_session, "ta"), await _org(db_session, "tb")
    g = await db_session.create_trial_grant(
        a, email_hash="h1", days=7, minutes=30, device_hash="d1", ip="10.0.0.1"
    )
    assert g is not None and (await db_session.get_trial_grant(a)).id == g.id
    assert await db_session.get_trial_grant(b) is None

    # same org, or same email hash -> None, no error
    assert await db_session.create_trial_grant(a, email_hash="h2", days=7, minutes=30) is None
    assert await db_session.create_trial_grant(b, email_hash="h1", days=7, minutes=30) is None
    assert await db_session.create_trial_grant(
        b, email_hash="h3", days=7, minutes=30, device_hash="d1", ip="10.0.0.1"
    )

    signals = await db_session.find_trial_abuse_signals(
        email_hash="h1", device_hash="d1", ip="10.0.0.1"
    )
    assert signals == {"email": 1, "device": 2, "ip": 2}
    future = datetime.now(timezone.utc) + timedelta(hours=1)
    assert (await db_session.find_trial_abuse_signals(ip="10.0.0.1", ip_since=future))["ip"] == 0
    assert await db_session.find_trial_abuse_signals(email_hash="nope") == {
        "email": 0, "device": 0, "ip": 0,
    }


@pytest.mark.asyncio
async def test_webhook_event_store(db_session):
    first = await db_session.insert_webhook_event_if_new(
        "stripe", "evt_1", livemode=False, type="invoice.paid", payload={"x": 1}
    )
    assert first is not None
    assert await db_session.insert_webhook_event_if_new(
        "stripe", "evt_1", livemode=False, type="invoice.paid"
    ) is None
    assert await db_session.insert_webhook_event_if_new(
        "razorpay", "evt_1", livemode=False, type="payment.captured"
    ) is not None  # same id, other provider

    await db_session.mark_webhook_event(first, "failed", "boom")
    ev = await db_session.get_webhook_event(first)
    assert (ev.status, ev.attempts, ev.last_error, ev.processed_at) == ("failed", 1, "boom", None)
    assert first in [e.id for e in await db_session.list_webhook_events("failed")]

    await db_session.mark_webhook_event(first, "processed")
    ev = await db_session.get_webhook_event(first)
    assert (ev.status, ev.attempts, ev.last_error) == ("processed", 2, None)
    assert ev.processed_at is not None
    assert first not in [e.id for e in await db_session.list_webhook_events("failed")]
    with pytest.raises(ValueError):
        await db_session.mark_webhook_event(first, "bogus")
