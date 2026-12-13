"""Partner slice 8: commission admin routes and manual fees, real Postgres."""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

import api.routes.commission_admin as mod
import api.services.auth.depends as depends
import api.services.commission.engine as engine_mod
from api.db.db_client import DBClient
from api.services.auth.depends import get_superuser

LINKED = datetime(2026, 10, 1, tzinfo=UTC)
PAID = datetime(2026, 11, 10, tzinfo=UTC)
NOW = datetime(2026, 12, 10, tzinfo=UTC)
JAN = datetime(2027, 1, 10, tzinfo=UTC)


@pytest.fixture
async def db(test_engine, monkeypatch):
    client = DBClient()
    for m in (mod, engine_mod):
        monkeypatch.setattr(m, "db_client", client)
    yield client
    await client.engine.dispose()


async def _sql(db, sql, params=None):
    async with db.async_session() as s:
        r = await s.execute(text(sql), params or {})
        rows = r.fetchall() if r.returns_rows else None
        await s.commit()
        return rows


async def _org(db, org_type="customer", partner=None):
    return (await _sql(
        db,
        "INSERT INTO organizations (provider_id, org_type, partner_org_id, partner_linked_at) "
        "VALUES (:p, :t, :po, :l) RETURNING id",
        {"p": f"ca-{uuid.uuid4().hex}", "t": org_type, "po": partner, "l": LINKED if partner else None},
    ))[0][0]


async def _admin(db):
    u, _ = await db.get_or_create_user_by_provider_id(f"su-{uuid.uuid4().hex[:10]}")
    return SimpleNamespace(id=u.id, role="super_admin", is_superuser=True)


def _client(admin):
    app = FastAPI()
    app.include_router(mod.router)
    if admin is not None:
        app.dependency_overrides[get_superuser] = lambda: admin
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def _audit(db, action):
    return await _sql(
        db, "SELECT before, after, reason FROM admin_audit_log WHERE action = :a ORDER BY id", {"a": action}
    )


C = "/superuser/commission"
ROUTES = [
    ("GET", f"{C}/tiers"), ("PUT", f"{C}/tiers"), ("GET", f"{C}/fx-rates"), ("PUT", f"{C}/fx-rates"),
    ("GET", f"{C}/trial-cap"), ("PUT", f"{C}/trial-cap"),
    ("GET", f"{C}/partners/1/override"), ("PUT", f"{C}/partners/1/override"),
    ("GET", f"{C}/statements"), ("GET", f"{C}/statements/preview"), ("GET", f"{C}/statements/1"),
    ("POST", f"{C}/statements/close"), ("POST", f"{C}/statements/1/mark-paid"),
    ("POST", f"{C}/manual-fees"), ("POST", f"{C}/adjustments"),
    ("PUT", "/superuser/organizations/1/partner"),
]


async def test_non_superuser_gets_403_everywhere(monkeypatch):
    async def normal_user(*a, **k):
        return SimpleNamespace(id=1, is_superuser=False)

    monkeypatch.setattr(depends, "get_user", normal_user)
    async with _client(None) as c:
        for method, path in ROUTES:
            r = await c.request(method, path, json={})
            assert r.status_code == 403, (method, path, r.status_code)


async def test_tier_validation_and_update_audited(db):
    admin = await _admin(db)
    t = lambda n, m, p=1000, u=500: {"name": n, "min_gbp_minor": m, "package_bps": p, "topup_bps": u}  # noqa: E731
    async with _client(admin) as c:
        for bad in (
            [t("A", 100)],                              # first not 0
            [t("A", 0), t("B", 0)],                     # not ascending
            [t("A", 0), t("B", 500), t("C", 400)],
            [t("A", 0, p=10001)],                       # bps range
            [],
            [t("A", 0), t("a", 5)],                     # duplicate name
        ):
            r = await c.put(f"{C}/tiers", json={"tiers": bad})
            assert r.status_code in (422,), bad
        before = (await c.get(f"{C}/tiers")).json()["tiers"]
        good = [t("Lead", 0, 1200, 800), t("Pro", 300000, 2200, 1300)]
        try:
            r = await c.put(f"{C}/tiers", json={"tiers": good})
            assert r.status_code == 200 and r.json()["tiers"] == good
            assert (await c.get(f"{C}/tiers")).json()["tiers"] == good
            rows = await _audit(db, "commission.tiers_updated")
            assert rows[-1].before["tiers"] == before and rows[-1].after["tiers"] == good
        finally:
            await c.put(f"{C}/tiers", json={"tiers": before})


async def test_fx_trial_cap_and_override(db):
    admin = await _admin(db)
    partner = await _org(db, "partner")
    async with _client(admin) as c:
        r = await c.put(f"{C}/fx-rates", json={"rates": {"usd": 0.79, "INR": "0.0094"}})
        assert r.json()["rates"] == {"USD": "0.79", "INR": "0.0094"}
        assert (await c.put(f"{C}/fx-rates", json={"rates": {"GBP": 1}})).status_code == 422
        assert (await c.put(f"{C}/trial-cap", json={"value": 9})).json() == {"value": 9}
        assert (await c.get(f"{C}/trial-cap")).json() == {"value": 9}

        url = f"{C}/partners/{partner}/override"
        assert (await c.put(url, json={"rate_bps": 1800})).json()["topup_bps"] == 1800
        r = (await c.put(url, json={"package_bps": 2100})).json()
        assert (r["package_bps"], r["topup_bps"]) == (2100, None)
        assert (await c.put(url, json={"rate_bps": 1, "topup_bps": 2})).status_code == 422
        assert (await c.put(url, json={"rate_bps": 10001})).status_code == 422
        assert (await c.put(url, json={"rate_bps": None})).json()["package_bps"] is None
        assert (await c.get(f"{C}/partners/{await _org(db)}/override")).status_code == 404
        rows = await _audit(db, "commission.override_updated")
        assert any(x.before["package_bps"] == 1800 for x in rows)


async def test_manual_fee_exactly_once_balanced_and_earns(db):
    admin = await _admin(db)
    partner = await _org(db, "partner")
    client = await _org(db, partner=partner)
    key = f"fee-{uuid.uuid4().hex}"
    body = {"client_org_id": client, "amount_minor": 50000, "currency": "gbp",
            "description": "Agent build", "idempotency_key": key, "paid_at": PAID.isoformat()}
    async with _client(admin) as c:
        r1 = await c.post(f"{C}/manual-fees", json=body)
        r2 = await c.post(f"{C}/manual-fees", json=body)
        assert r1.status_code == r2.status_code == 200, r1.text
        assert r1.json()["created"] is True and r2.json()["created"] is False
        assert r1.json()["id"] == r2.json()["id"]
        r3 = await c.post(f"{C}/manual-fees", json={**body, "amount_minor": 1})
        assert r3.status_code == 409 and r3.json()["detail"]["code"] == "idempotency_key_conflict"
        bad = await c.post(f"{C}/manual-fees", json={**body, "client_org_id": partner,
                                                      "idempotency_key": "x"})
        assert bad.status_code == 404
        assert (await c.post(f"{C}/manual-fees", json={**body, "amount_minor": -5})).status_code == 422

        pid = r1.json()["id"]
        assert (await _sql(db, "SELECT count(*) FROM payments WHERE provider='manual' "
                               "AND provider_payment_id=:k", {"k": key}))[0][0] == 1
        entries = await _sql(
            db, "SELECT e.account, e.amount FROM ledger_entries e JOIN ledger_transactions t "
                "ON t.id = e.txn_id WHERE t.idempotency_key = :k", {"k": f"pay:{pid}"})
        assert sorted((a, float(v)) for a, v in entries) == [
            ("clearing", 500.0), ("revenue", -500.0)]
        inv = await db.check_ledger_invariants()
        # C and D are global; other test files leave unbalanced orgs and grant-less payments on purpose.
        assert not inv["B"] and not {str(client), str(partner)} & set(map(str, inv["C"]))
        assert len(await _audit(db, "commission.manual_fee_created")) >= 1

        # earns the package rate (Bronze 15% of 50000 = 7500)
        pv = (await c.get(f"{C}/statements/preview",
                          params={"partner_org_id": partner, "period": "2026-11"})).json()
        assert pv["totals"]["GBP"]["earned"] == 7500 and pv["package_rate_bps"] == 1500
        assert pv["totals"]["GBP"]["package_net"] == 50000


async def test_close_mark_paid_adjustment_audited(db, monkeypatch):
    admin = await _admin(db)
    partner = await _org(db, "partner")
    client = await _org(db, partner=partner)
    await db.upsert_billing_setting("commission.fx_rates", {"USD": "0.79"})
    # adjustment lands in 2026-12; the engine clock is January so 2026-12 can close
    monkeypatch.setattr(mod, "datetime", SimpleNamespace(now=lambda tz=None: NOW))
    monkeypatch.setattr(engine_mod, "datetime", SimpleNamespace(now=lambda tz=None: JAN))
    async with _client(admin) as c:
        await c.post(f"{C}/manual-fees", json={
            "client_org_id": client, "amount_minor": 10000, "currency": "GBP",
            "description": "setup", "idempotency_key": f"k-{uuid.uuid4().hex}",
            "paid_at": PAID.isoformat()})
        adj = await c.post(f"{C}/adjustments", json={
            "partner_org_id": partner, "currency": "GBP", "amount_minor": -200,
            "category": "package", "reason": "goodwill"})
        assert adj.status_code == 200, adj.text
        assert (await c.post(f"{C}/adjustments", json={
            "partner_org_id": partner, "currency": "GBP", "amount_minor": 0,
            "category": "package", "reason": "x"})).status_code == 422

        r = await c.post(f"{C}/statements/close", json={"period": "2026-12", "partner_org_id": partner})
        assert r.status_code == 200, r.text
        sid = r.json()["results"][0]["statement_id"]
        again = await c.post(f"{C}/statements/close", json={"period": "2026-12", "partner_org_id": partner})
        assert again.json()["results"][0]["statement_id"] == sid
        assert len(await _audit(db, "commission.statement_closed")) >= 1
        assert (await c.post(f"{C}/statements/close", json={"period": "2027-01",
                                                            "partner_org_id": partner})).status_code == 409

        d = (await c.get(f"{C}/statements/{sid}")).json()
        assert d["totals"]["GBP"]["payable"] == 1500 - 200 and len(d["lines"]) == 2
        lst = (await c.get(f"{C}/statements", params={"partner_org_id": partner})).json()
        assert [s["id"] for s in lst["statements"]] == [sid]

        p = await c.post(f"{C}/statements/{sid}/mark-paid", json={"paid_reference": "BACS-1"})
        assert p.json()["status"] == "paid"
        await c.post(f"{C}/statements/{sid}/mark-paid", json={"paid_reference": "BACS-2"})
        assert len(await _audit(db, "commission.statement_paid")) >= 1
        assert (await c.post(f"{C}/statements/999999/mark-paid", json={"paid_reference": "x"})).status_code == 404


async def test_relink_sweeps_old_partner_first(db):
    admin = await _admin(db)
    old, new = await _org(db, "partner"), await _org(db, "partner")
    client = await _org(db, partner=old)
    pay = uuid.uuid4()
    await _sql(db, "INSERT INTO payments (id, organization_id, provider, livemode, kind, amount_minor, "
                   "tax_minor, currency, status, paid_at) VALUES (:id, :o, 'manual', true, 'setup', "
                   "1000, 0, 'GBP', 'succeeded', :pa)", {"id": pay, "o": client, "pa": PAID})
    async with _client(admin) as c:
        url = f"/superuser/organizations/{client}/partner"
        assert (await c.put(url, json={"partner_org_id": new})).status_code == 422  # reason required
        r = await c.put(url, json={"partner_org_id": new, "reason": "moved"})
        assert r.status_code == 200 and r.json()["partner_org_id"] == new
        # the old partner got the accrual before the move
        rows = await _sql(db, "SELECT partner_org_id FROM commission_accruals WHERE payment_id = :p", {"p": pay})
        assert [x[0] for x in rows] == [old]
        assert (await c.put(url, json={"partner_org_id": client, "reason": "x"})).status_code == 404
        r = await c.put(url, json={"partner_org_id": None, "reason": "unlink"})
        assert r.json() == {"partner_org_id": None, "partner_linked_at": None}
        assert (await c.put(f"/superuser/organizations/{old}/partner",
                            json={"partner_org_id": new, "reason": "x"})).status_code == 404
        rows = await _audit(db, "commission.client_relinked")
        assert rows[-2].reason == "moved" and rows[-2].before["partner_org_id"] == old
