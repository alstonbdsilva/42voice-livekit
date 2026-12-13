"""Super-admin billing routes (billing slice 14): real Postgres, fake provider."""

import uuid
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

import api.routes.billing_admin as mod
import api.services.auth.depends as depends
import api.services.billing.flags as flags_mod
from api.db.db_client import DBClient
from api.services.auth.depends import get_superuser
from api.services.billing.providers import base
from api.services.billing.providers.fake import FakeProvider


@pytest.fixture
async def db(test_engine, monkeypatch):
    client = DBClient()
    monkeypatch.setattr(mod, "db_client", client)
    yield client
    await client.engine.dispose()


async def _admin(db):
    u, _ = await db.get_or_create_user_by_provider_id(f"su-{uuid.uuid4().hex[:10]}")
    return SimpleNamespace(id=u.id, role="super_admin", is_superuser=True)


async def _org(db):
    tag = uuid.uuid4().hex[:10]
    u, _ = await db.get_or_create_user_by_provider_id(f"u-{tag}")
    org, _ = await db.get_or_create_organization_by_provider_id(f"org-{tag}", u.id)
    await db.ensure_billing_account(org.id)
    return org.id


def _client(admin):
    app = FastAPI()
    app.include_router(mod.router)
    if admin is not None:
        app.dependency_overrides[get_superuser] = lambda: admin
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def _audit_rows(db, action):
    async with db.async_session() as s:
        return (
            await s.execute(
                text("SELECT target_id, reason FROM admin_audit_log WHERE action = :a"),
                {"a": action},
            )
        ).all()


ROUTES = [
    ("GET", "/billing/admin/settings"),
    ("PUT", "/billing/admin/settings"),
    ("GET", "/billing/admin/plans"),
    ("POST", "/billing/admin/plans"),
    ("PUT", "/billing/admin/plans/1"),
    ("POST", "/billing/admin/cutover/start-ledger"),
    ("GET", "/billing/admin/invariants"),
    ("GET", "/billing/admin/orgs/1"),
    ("POST", "/billing/admin/orgs/1/adjust"),
    ("POST", "/billing/admin/orgs/1/extend-trial"),
    ("GET", "/billing/admin/webhook-events"),
    ("POST", "/billing/admin/webhook-events/1/retry"),
    ("GET", "/billing/admin/payments"),
    ("POST", "/billing/admin/payments/x/clear-review"),
]


async def test_non_superuser_gets_403_everywhere(monkeypatch):
    async def normal_user(*a, **k):
        return SimpleNamespace(id=1, is_superuser=False)

    monkeypatch.setattr(depends, "get_user", normal_user)
    async with _client(None) as c:
        for method, path in ROUTES:
            r = await c.request(method, path, json={})
            assert r.status_code == 403, (method, path, r.status_code)


async def test_plan_and_price_round_trip(db):
    admin = await _admin(db)
    async with _client(admin) as c:
        r = await c.post(
            "/billing/admin/plans",
            json={"name": "Starter-admin", "minutes": 100,
                  "prices": [{"currency": "usd", "amount_minor": 1000},
                             {"currency": "INR", "amount_minor": 79900}]},
        )
        assert r.status_code == 201, r.text
        plan = r.json()
        assert {(p["currency"], p["amount_minor"]) for p in plan["prices"]} == {
            ("USD", 1000), ("INR", 79900)}
        usd_id = next(p["id"] for p in plan["prices"] if p["currency"] == "USD")

        # edit: USD changes (new row), INR dropped, GBP added
        r = await c.put(
            f"/billing/admin/plans/{plan['id']}",
            json={"name": "Starter-admin", "minutes": 100,
                  "prices": [{"currency": "USD", "amount_minor": 1200},
                             {"currency": "GBP", "amount_minor": 900}]},
        )
        assert r.status_code == 200, r.text
        got = {p["currency"]: p for p in r.json()["prices"]}
        assert set(got) == {"USD", "GBP"} and got["USD"]["amount_minor"] == 1200
        assert got["USD"]["id"] != usd_id
        assert (await db.get_active_plan_price(plan["id"], "USD")).amount_minor == 1200

        r = await c.post("/billing/admin/plans",
                         json={"name": "Bad", "minutes": 5, "kind": "subscription"})
        assert r.status_code == 422  # subscription needs month/year
    assert len(await _audit_rows(db, "billing.plan_updated")) == 1


async def test_settings_take_effect(db, monkeypatch):
    admin = await _admin(db)
    # This test commits settings to the shared DB; restore them so later tests see defaults.
    plat = mod.platform_client
    saved = {k: await plat.get_platform_config_value(k) for k in ('billing.flags', 'billing.trial')}
    saved_regions = await db.get_billing_setting('billing.regions')
    try:
        flags_mod.invalidate_flags_cache()
        assert await flags_mod.ledger_reads_enabled() is False  # primes the cache
        async with _client(admin) as c:
            r = await c.put(
                "/billing/admin/settings",
                json={"regions": {"inr": ["in"], "GBP": ["GB"]},
                      "trial": {"days": 3, "minutes": 5, "blocked_email_domains": ["x.test"]},
                      "flags": {"ledger_reads": True}},
            )
            assert r.status_code == 200, r.text
            assert (await c.put("/billing/admin/settings", json={"trial": {"nope": 1}})).status_code == 422
        assert await db.get_billing_setting("billing.regions") == {"INR": ["IN"], "GBP": ["GB"]}
        cfg = await mod.trial_mod.get_trial_config()
        assert (cfg["days"], cfg["minutes"], cfg["blocked_email_domains"]) == (3, 5, ["x.test"])
        assert await flags_mod.ledger_reads_enabled() is True  # cache was invalidated
        assert len(await _audit_rows(db, "billing.settings_updated")) >= 1
    finally:
        for k, v in saved.items():
            await plat.upsert_platform_config(k, v or {})
        await db.upsert_billing_setting('billing.regions', saved_regions or {})
        flags_mod.invalidate_flags_cache()


async def test_admin_grant_is_idempotent_and_audited(db):
    admin, org = await _admin(db), await _org(db)
    body = {"minutes": 10, "reason": "goodwill", "idempotency_key": uuid.uuid4().hex}
    async with _client(admin) as c:
        r1 = await c.post(f"/billing/admin/orgs/{org}/adjust", json=body)
        r2 = await c.post(f"/billing/admin/orgs/{org}/adjust", json=body)
        view = await c.get(f"/billing/admin/orgs/{org}")
    assert (r1.json()["applied"], r2.json()["applied"]) == (True, False)
    assert r1.json()["grant_id"] == r2.json()["grant_id"]
    assert float((await db.get_billing_state(org))["available"]) == 10
    assert view.status_code == 200 and len(view.json()["lots"]) == 1
    rows = [r for r in await _audit_rows(db, "billing.minutes_granted") if r.target_id == org]
    assert len(rows) == 1 and rows[0].reason == "goodwill"


async def test_extend_trial(db):
    admin, org = await _admin(db), await _org(db)
    async with _client(admin) as c:
        r = await c.post(
            f"/billing/admin/orgs/{org}/extend-trial",
            json={"days": 5, "minutes": 7, "reason": "ask", "idempotency_key": uuid.uuid4().hex},
        )
    assert r.status_code == 200, r.text
    assert float((await db.get_billing_state(org))["available"]) == 7
    assert (await db.get_billing_account(org)).trial_ends_at is not None


async def test_invariants_and_cutover(db):
    admin = await _admin(db)
    async with _client(admin) as c:
        r = await c.get("/billing/admin/invariants")
        assert r.status_code == 200 and isinstance(r.json()["clean"], bool)
        assert set(r.json()["checks"]) == {"B", "C", "D", "E"}
        r = await c.post("/billing/admin/cutover/start-ledger")
        assert r.status_code == 200 and "accounts_stamped" in r.json()


async def test_webhook_retry_calls_process(db, monkeypatch):
    admin = await _admin(db)
    calls = []

    async def fake_process(event_id):
        calls.append(event_id)
        return "processed"

    monkeypatch.setattr(mod, "process_webhook_event", fake_process)
    await db.insert_webhook_event_if_new(
        "stripe", f"evt_{uuid.uuid4().hex}", livemode=False, type="x.y", payload={}
    )
    ev = (await db.list_webhook_events(None, limit=1))[0]
    await db.mark_webhook_event(ev.id, "failed", "boom")
    async with _client(admin) as c:
        listed = await c.get("/billing/admin/webhook-events?status=failed")
        r = await c.post(f"/billing/admin/webhook-events/{ev.id}/retry")
    assert ev.id in [e["id"] for e in listed.json()]
    assert r.json() == {"outcome": "processed"} and calls == [ev.id]
