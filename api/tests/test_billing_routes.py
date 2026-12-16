"""Client payment routes (billing slice 10): real Postgres, fake provider."""

import uuid
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

import api.routes.billing as billing_mod
import api.routes.billing_payments as pay_mod
import api.services.billing.access as access_mod
import api.services.billing.checkout as checkout_mod
from api.db.db_client import DBClient
from api.db.models import PlanModel
from api.services.auth.depends import get_user
from api.services.billing import geo
from api.services.billing.providers import base
from api.services.billing.providers.fake import FakeProvider


@pytest.fixture
async def db(test_engine, monkeypatch):
    client = DBClient()
    for mod in (billing_mod, pay_mod, access_mod, checkout_mod):
        monkeypatch.setattr(mod, "db_client", client)
    yield client
    await client.engine.dispose()


@pytest.fixture(autouse=True)
def _dev_country(monkeypatch):
    # Strict geo pricing needs a verified IP country; tests are US unless they override.
    monkeypatch.setattr(geo, "BILLING_DEV_COUNTRY", "US")


@pytest.fixture(autouse=True)
def _no_redis(monkeypatch):
    async def ok(*a, **k):
        return True

    monkeypatch.setattr(checkout_mod.rate_limiter, "acquire_token", ok)


@pytest.fixture(autouse=True)
def _ledger_on(monkeypatch):
    async def on():
        return True

    monkeypatch.setattr(checkout_mod, "ledger_reads_enabled", on)


@pytest.fixture
def stripe():
    p = FakeProvider(code="stripe")
    base.register_provider(p)
    yield p
    base._instances.pop("stripe", None)


@pytest.fixture
def razorpay():
    p = FakeProvider(code="razorpay")
    p.supports_off_session = False
    base.register_provider(p)
    yield p
    base._instances.pop("razorpay", None)


async def _org(db, country="US", currency="USD"):
    """(org_id, admin_user, member_user); the admin is the org creator."""
    tag = uuid.uuid4().hex[:10]
    admin, _ = await db.get_or_create_user_by_provider_id(f"adm-{tag}")
    member, _ = await db.get_or_create_user_by_provider_id(f"mem-{tag}")
    org, _ = await db.get_or_create_organization_by_provider_id(f"org-{tag}", admin.id)
    async with db.async_session() as s:
        await s.execute(
            text("UPDATE organizations SET created_by_user_id = :u WHERE id = :o"),
            {"u": admin.id, "o": org.id},
        )
        await s.commit()
    await db.update_billing_account(org.id, country=country, currency=currency)

    def u(user):
        return SimpleNamespace(
            id=user.id, selected_organization_id=org.id, is_superuser=False,
            role="normal_user", email=f"{user.id}@x.test",
        )

    return org.id, u(admin), u(member)


async def _plan(db, kind="pack", prices=(("USD", 1000),), minutes=60):
    async with db.async_session() as s:
        p = PlanModel(
            name="P", minutes=minutes, price_usd_cents=1000, kind=kind,
            interval="one_time" if kind == "pack" else "month",
        )
        s.add(p)
        await s.flush()
        pid = p.id
        await s.commit()
    await db.set_plan_prices(pid, [{"currency": c, "amount_minor": a} for c, a in prices])
    return pid, {c: (await db.get_active_plan_price(pid, c)).id for c, _ in prices}


def _client(user):
    app = FastAPI()
    app.include_router(pay_mod.router)
    app.include_router(billing_mod.router)
    app.dependency_overrides[get_user] = lambda: user
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def _pm(db, org):
    return await db.upsert_payment_method(
        org, "stripe", f"pm_{uuid.uuid4().hex}", livemode=False, type="card",
        brand="visa", last4="4242",
    )


async def _sub(db, org, plan, price, **kw):
    return await db.upsert_subscription(
        org, f"sub_{uuid.uuid4().hex}", plan_id=plan, plan_price_id=price,
        provider="stripe", livemode=False, status="active", **kw,
    )


async def test_checkout_creates_pending_payment(db, stripe):
    org, admin, _ = await _org(db)
    plan, prices = await _plan(db)
    async with _client(admin) as c:
        r = await c.post("/billing/checkout", json={"plan_price_id": prices["USD"]})
    assert r.status_code == 200, r.text
    body = r.json()
    p = await db.get_payment(org, body["order_id"])
    assert p.status == "pending" and p.kind == "pack" and p.amount_minor == 1000
    assert p.provider_checkout_id and body["checkout_url"].endswith(str(p.id))
    assert ("create_checkout", str(p.id)) in stripe.calls


async def test_checkout_errors(db, stripe):
    org, admin, _ = await _org(db)
    plan, prices = await _plan(db, prices=(("USD", 1000), ("GBP", 800)))
    sub_plan, sub_prices = await _plan(db, kind="subscription", prices=(("USD", 2000),))
    async with _client(admin) as c:
        r = await c.post("/billing/checkout", json={"plan_price_id": 99999999})
        assert (r.status_code, r.json()["detail"]["code"]) == (404, "plan_not_found")
        r = await c.post("/billing/checkout", json={"plan_price_id": prices["GBP"]})
        assert (r.status_code, r.json()["detail"]["code"]) == (409, "currency_mismatch")
        await _sub(db, org, sub_plan, sub_prices["USD"])
        r = await c.post("/billing/checkout", json={"plan_price_id": sub_prices["USD"]})
        assert (r.status_code, r.json()["detail"]["code"]) == (409, "subscription_exists")
    _, admin2, _ = await _org(db)
    await db.update_billing_account(admin2.selected_organization_id, country=None, currency=None)
    async with _client(admin2) as c:
        r = await c.post("/billing/checkout", json={"plan_price_id": prices["USD"]})
    assert (r.status_code, r.json()["detail"]["code"]) == (422, "billing_country_required")


async def test_provider_not_configured_503(db):
    _, admin, _ = await _org(db)
    _, prices = await _plan(db)
    base._instances.pop("stripe", None)
    async with _client(admin) as c:
        r = await c.post("/billing/checkout", json={"plan_price_id": prices["USD"]})
    assert (r.status_code, r.json()["detail"]["code"]) == (503, "provider_not_configured")


async def test_adapter_not_supported_maps_to_409(db, stripe):
    org, admin, _ = await _org(db)
    plan, prices = await _plan(db, kind="subscription", prices=(("USD", 2000),))

    class NotSupported(NotImplementedError):
        code = "not_supported"

    async def boom(**kw):
        raise NotSupported()

    stripe.create_subscription_checkout = boom
    async with _client(admin) as c:
        r = await c.post("/billing/checkout", json={"plan_price_id": prices["USD"]})
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "not_supported")
    assert (await db.list_payments(org))[0].status == "failed"


async def test_non_admin_member_gets_403(db, stripe):
    org, admin, member = await _org(db)
    plan, prices = await _plan(db)
    pm = await _pm(db, org)
    async with _client(member) as c:
        calls = [
            c.post("/billing/checkout", json={"plan_price_id": prices["USD"]}),
            c.post("/billing/payment-methods/setup"),
            c.post(f"/billing/payment-methods/{pm.id}/default"),
            c.delete(f"/billing/payment-methods/{pm.id}"),
            c.post("/billing/subscription/cancel"),
            c.post("/billing/subscription/resume"),
            c.put("/billing/profile", json={"country": "US"}),
        ]
        for coro in calls:
            r = await coro
            assert (r.status_code, r.json()["detail"]["code"]) == (403, "not_billing_admin")
        assert (await c.get("/billing/payment-methods")).status_code == 200
        assert (await c.get("/billing/state")).status_code == 200
    async with _client(admin) as c:
        assert (await c.put("/billing/profile", json={"country": "US"})).status_code == 200
    async with _client(SimpleNamespace(**{**vars(member), "is_superuser": True})) as c:
        assert (await c.put("/billing/profile", json={"country": "US"})).status_code == 200
    # a role alone is not billing admin of this org
    async with _client(SimpleNamespace(**{**vars(member), "role": "partner_admin"})) as c:
        assert (await c.put("/billing/profile", json={"country": "US"})).status_code == 403


async def test_cross_org_isolation(db, stripe):
    org_a, admin_a, _ = await _org(db)
    org_b, admin_b, _ = await _org(db)
    plan, prices = await _plan(db)
    pm_b = await _pm(db, org_b)
    await db.set_default_payment_method(org_b, pm_b.id)
    await _sub(db, org_b, plan, prices["USD"])
    async with _client(admin_b) as c:
        order_b = (await c.post("/billing/checkout", json={"plan_price_id": prices["USD"]})).json()["order_id"]
    async with _client(admin_a) as c:
        r = await c.post(f"/billing/payment-methods/{pm_b.id}/default")
        assert (r.status_code, r.json()["detail"]["code"]) == (404, "payment_method_not_found")
        assert (await c.delete(f"/billing/payment-methods/{pm_b.id}")).status_code == 404
        assert (await c.get("/billing/payment-methods")).json() == []
        assert (await c.get("/billing/subscription")).json() is None
        r = await c.post("/billing/subscription/cancel")
        assert (r.status_code, r.json()["detail"]["code"]) == (404, "no_subscription")
        assert (await c.post("/billing/subscription/resume")).status_code == 404
        assert (await c.get(f"/billing/orders/{order_b}")).status_code == 404
    assert (await db.get_payment_method(org_b, pm_b.id)).status == "active"
    assert not (await db.get_live_subscription(org_b)).cancel_at_period_end
    assert not [x for x in stripe.calls if x[0] in ("detach_payment_method", "set_cancel_at_period_end")]


async def test_india_packs_only(db, razorpay, monkeypatch):
    monkeypatch.setattr(geo, "BILLING_DEV_COUNTRY", "IN")
    org, admin, _ = await _org(db, country="IN", currency="INR")
    pack, pack_prices = await _plan(db, prices=(("INR", 80000),))
    sub, sub_prices = await _plan(db, kind="subscription", prices=(("INR", 160000),))
    async with _client(admin) as c:
        r = await c.post("/billing/checkout", json={"plan_price_id": sub_prices["INR"]})
        assert (r.status_code, r.json()["detail"]["code"]) == (409, "not_supported")
        assert await db.list_payments(org) == []
        r = await c.post("/billing/checkout", json={"plan_price_id": pack_prices["INR"]})
        assert r.status_code == 200
        r = await c.post("/billing/payment-methods/setup")
        assert (r.status_code, r.json()["detail"]["code"]) == (409, "not_supported")


async def test_order_status(db, stripe):
    org, admin, member = await _org(db)
    plan, prices = await _plan(db, minutes=75)
    async with _client(admin) as c:
        oid = (await c.post("/billing/checkout", json={"plan_price_id": prices["USD"]})).json()["order_id"]
    async with _client(member) as c:
        r = await c.get(f"/billing/orders/{oid}")
        assert r.json() == {"order_id": oid, "status": "pending", "kind": "pack", "minutes_granted": 0, "invoice_url": None}
        await db.update_payment(org, oid, status="succeeded", invoice_url="https://inv.test/1")
        j = (await c.get(f"/billing/orders/{oid}")).json()
        assert (j["status"], j["minutes_granted"], j["invoice_url"]) == ("succeeded", 75, "https://inv.test/1")
        assert (await c.get("/billing/orders/not-a-uuid")).status_code == 404
        assert (await c.get(f"/billing/orders/{uuid.uuid4()}")).status_code == 404


async def test_set_default_and_detach(db, stripe):
    org, admin, _ = await _org(db)
    plan, prices = await _plan(db, kind="subscription", prices=(("USD", 2000),))
    await db.update_billing_account(org, provider_customer_id="cus_1")
    pm1, pm2 = await _pm(db, org), await _pm(db, org)
    async with _client(admin) as c:
        r = await c.post(f"/billing/payment-methods/{pm1.id}/default")
        assert [(m["id"], m["is_default"]) for m in r.json()] == [(pm1.id, True), (pm2.id, False)]
        r = await c.post(f"/billing/payment-methods/{pm2.id}/default")
        assert [m["is_default"] for m in r.json()] == [False, True]
        await _sub(db, org, plan, prices["USD"])
        r = await c.delete(f"/billing/payment-methods/{pm2.id}")
        assert (r.status_code, r.json()["detail"]["code"]) == (409, "method_in_use")
        assert (await c.delete(f"/billing/payment-methods/{pm1.id}")).status_code == 204
        assert [m["id"] for m in (await c.get("/billing/payment-methods")).json()] == [pm2.id]
        assert (await c.delete(f"/billing/payment-methods/{pm1.id}")).status_code == 404
    assert ("detach_payment_method", pm1.provider_pm_id) in stripe.calls


async def test_subscription_cancel_resume(db, stripe):
    org, admin, _ = await _org(db)
    plan, prices = await _plan(db, kind="subscription", prices=(("USD", 2000),))
    async with _client(admin) as c:
        assert (await c.get("/billing/subscription")).json() is None
        sub = await _sub(db, org, plan, prices["USD"])
        r = await c.post("/billing/subscription/cancel", json={"at_period_end": True})
        assert r.status_code == 200 and r.json()["cancel_at_period_end"] is True
        assert ("set_cancel_at_period_end", sub.provider_subscription_id, True) in stripe.calls
        r = await c.post("/billing/subscription/resume")
        assert r.json()["cancel_at_period_end"] is False and r.json()["price"]["amount_minor"] == 2000
        await db.update_subscription(org, sub.id, status="canceled")
        r = await c.post("/billing/subscription/resume")
        assert (r.status_code, r.json()["detail"]["code"]) == (409, "already_ended")


async def test_state_action_url_and_ledger(db, stripe):
    org, admin, _ = await _org(db)
    plan, prices = await _plan(db)
    async with _client(admin) as c:
        assert (await c.get("/billing/state")).json()["action_url"] is None
        p = await db.create_payment(
            org, provider="stripe", livemode=False, kind="pack", plan_id=plan,
            plan_price_id=prices["USD"], amount_minor=1000, currency="USD",
            status="requires_action", invoice_url="https://sca.test/x",
        )
        assert (await c.get("/billing/state")).json()["action_url"] == "https://sca.test/x"
        await db.grant_minutes(org, 5, "pack", f"t:{p.id}", None)
        r = await c.get("/billing/ledger?limit=10")
        assert r.status_code == 200 and float(r.json()["entries"][0]["minutes_delta"]) == 5


async def test_checkout_strict_geo(db, stripe, razorpay, monkeypatch):
    _, admin, _ = await _org(db, country="IN", currency="INR")
    _, prices = await _plan(db, prices=(("INR", 80000),))
    async with _client(admin) as c:  # IN account, non-IN visitor
        r = await c.post("/billing/checkout", json={"plan_price_id": prices["INR"]})
        assert (r.status_code, r.json()["detail"]["code"]) == (409, "region_mismatch")
        monkeypatch.setattr(geo, "BILLING_DEV_COUNTRY", "")  # unknown: fail closed
        r = await c.post("/billing/checkout", json={"plan_price_id": prices["INR"]})
        assert (r.status_code, r.json()["detail"]["code"]) == (409, "country_unverified")


async def test_checkout_refused_while_calls_ignore_the_ledger(db, stripe, monkeypatch):
    """Flag off: the call gate reads the old tables, so ledger minutes are unusable."""

    async def off():
        return False

    monkeypatch.setattr(checkout_mod, "ledger_reads_enabled", off)
    org, admin, _ = await _org(db)
    _, prices = await _plan(db)
    async with _client(admin) as c:
        r = await c.post("/billing/checkout", json={"plan_price_id": prices["USD"]})
    assert r.status_code == 503
    assert r.json()["detail"]["code"] == "billing_not_enabled"
    assert await db.list_payments(org) == []
