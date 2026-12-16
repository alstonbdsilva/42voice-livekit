"""Billing leftovers C: checkout reuses provider ids; admin clawback."""

import uuid

import httpx
import pytest
from sqlalchemy import text

from api.services.billing.providers import base
from api.services.billing.providers import stripe as sm
from api.tests import test_billing_admin as adm
from api.tests import test_billing_routes as rt
from api.tests.test_billing_admin import _admin, _audit_rows, _org as _admin_org  # noqa: F401
from api.tests.test_billing_admin import db as admin_db  # noqa: F401
from api.tests.test_billing_routes import _dev_country, _ledger_on, _no_redis, _org, _plan  # noqa: F401
from api.tests.test_billing_routes import db as route_db  # noqa: F401


# ------------------------------------------------------------ checkout reuse
async def test_second_checkout_creates_no_customer_or_price(route_db):
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(f"{req.method} {req.url.path.removeprefix('/v1')}")
        p = calls[-1]
        if p == "POST /customers":
            return httpx.Response(200, json={"id": "cus_1"})
        if p == "POST /prices":
            return httpx.Response(200, json={"id": "price_1"})
        if p == "GET /customers/cus_1":
            return httpx.Response(200, json={"id": "cus_1"})
        if p == "GET /prices/price_1":
            return httpx.Response(200, json={"id": "price_1", "active": True})
        if p == "POST /checkout/sessions":
            return httpx.Response(200, json={"id": f"cs_{len(calls)}", "url": "https://stripe/x"})
        return httpx.Response(404, json={"error": {"code": "resource_missing"}})

    prov = sm.StripeProvider(
        "sk_test_x", "whsec", livemode=False, automatic_tax=False,
        transport=httpx.MockTransport(handler),
    )
    base.register_provider(prov)
    try:
        org, admin, _ = await _org(route_db)
        _, prices = await _plan(route_db)
        async with rt._client(admin) as c:
            for _i in range(2):
                r = await c.post("/billing/checkout", json={"plan_price_id": prices["USD"]})
                assert r.status_code == 200, r.text
        assert calls.count("POST /customers") == 1 and calls.count("POST /prices") == 1
        assert calls.count("POST /checkout/sessions") == 2
        acct = await route_db.get_billing_account(org)
        assert (acct.provider_customer_id, acct.livemode) == ("cus_1", False)
        price = await route_db.get_plan_price(prices["USD"])
        assert (price.provider_price_id, price.provider_livemode) == ("price_1", False)
    finally:
        base._instances.pop("stripe", None)


# ------------------------------------------------------------------ clawback
async def _lots(db, org):
    return {g.id: float(g.remaining) for g in await db.list_org_grants(org)}


async def test_clawback_reduces_balance_and_lots_earliest_expiry_first(admin_db):
    db = admin_db
    admin, org = await _admin(db), await adm._org(db)
    async with adm._client(admin) as c:
        late = await c.post(f"/billing/admin/orgs/{org}/adjust", json={
            "minutes": 10, "reason": "late", "idempotency_key": uuid.uuid4().hex,
            "expires_at": "2099-01-01T00:00:00Z"})
        soon = await c.post(f"/billing/admin/orgs/{org}/adjust", json={
            "minutes": 5, "reason": "soon", "idempotency_key": uuid.uuid4().hex,
            "expires_at": "2098-01-01T00:00:00Z"})
        body = {"minutes": -7, "reason": "clawback", "idempotency_key": uuid.uuid4().hex}
        r1 = await c.post(f"/billing/admin/orgs/{org}/adjust", json=body)
        r2 = await c.post(f"/billing/admin/orgs/{org}/adjust", json=body)
    assert r1.status_code == 200, r1.text
    assert (r1.json()["applied"], r2.json()["applied"]) == (True, False)
    lots = await _lots(db, org)
    assert lots[soon.json()["grant_id"]] == 0 and lots[late.json()["grant_id"]] == 8
    assert float((await db.get_billing_state(org))["available"]) == 8
    inv = await db.check_ledger_invariants()
    # D (payments) and E (holds) are global and other test files leave rows there.
    assert not inv["B"] and not set(inv["C"]) & {str(g) for g in lots}
    rows = [r for r in await _audit_rows(db, "billing.minutes_clawed_back") if r.target_id == org]
    assert len(rows) == 1 and rows[0].reason == "clawback"


async def test_over_clawback_is_409_and_changes_nothing(admin_db):
    db = admin_db
    admin, org = await _admin(db), await adm._org(db)
    async with adm._client(admin) as c:
        await c.post(f"/billing/admin/orgs/{org}/adjust", json={
            "minutes": 4, "reason": "grant", "idempotency_key": uuid.uuid4().hex})
        r = await c.post(f"/billing/admin/orgs/{org}/adjust", json={
            "minutes": -5, "reason": "too much", "idempotency_key": uuid.uuid4().hex})
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "insufficient_minutes")
    assert float((await db.get_billing_state(org))["available"]) == 4
