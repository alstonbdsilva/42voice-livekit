"""Partner slice 5: partner client routes against real Postgres."""

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI

import api.routes.partner_clients as mod
import api.routes.partner_commission as commission_mod
from api.services.auth.depends import get_user
from api.tests.test_commission_engine import _sql, db  # noqa: F401
from api.tests.test_partner_commission_routes import _new_user, _partner_with_admin, _user


@pytest.fixture(autouse=True)
async def _patch_routes(db, monkeypatch):  # noqa: F811
    monkeypatch.setattr(mod, "db_client", db)
    monkeypatch.setattr(commission_mod, "db_client", db)


def _http(user):
    app = FastAPI()
    app.include_router(mod.router)
    app.dependency_overrides[get_user] = lambda: user
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def _client_user(db, org, email):
    email = f"{uuid.uuid4().hex[:8]}-{email}"
    uid = await _new_user(db)
    await _sql(db, "UPDATE users SET email = :e, name = 'Acme' WHERE id = :u", {"e": email, "u": uid})
    await _sql(db, "UPDATE organizations SET created_by_user_id = :u WHERE id = :o", {"u": uid, "o": org})
    return uid


async def _usage(db, org, minutes, at):
    """One settled usage txn: wallet debit + consumed credit (same shape as the ledger writes)."""
    await _sql(
        db,
        "WITH t AS (INSERT INTO ledger_transactions (organization_id, kind, idempotency_key, created_at) "
        "VALUES (:o, 'usage', :k, :at) RETURNING id) "
        "INSERT INTO ledger_entries (txn_id, organization_id, account, unit, amount, created_at) "
        "SELECT t.id, :o, a, 'min', v, :at FROM t, (VALUES ('wallet', -CAST(:m AS numeric)), "
        "('consumed', CAST(:m AS numeric))) x(a, v)",
        {"o": org, "k": f"u-{uuid.uuid4().hex}", "m": minutes, "at": at},
    )


async def _world(db):
    pa, ua, (ca,) = await _partner_with_admin(db)
    pb, _, (cb,) = await _partner_with_admin(db)
    await _client_user(db, ca, "a@client.test")
    await _client_user(db, cb, "b@client.test")
    return pa, ua, ca, pb, cb


async def test_foreign_client_404_on_every_route(db):  # noqa: F811
    pa, ua, ca, pb, cb = await _world(db)
    async with _http(_user(ua, pa)) as c:
        for method, path in (
            ("GET", f"/partner/clients/{cb}"),
            ("GET", f"/partner/clients/{cb}/usage"),
            ("POST", f"/partner/clients/{cb}/act-as/start"),
            ("GET", "/partner/clients/99999999"),
            ("GET", f"/partner/clients/{pa}"),  # own partner org is not a client
        ):
            r = await c.request(method, path)
            assert r.status_code == 404, (method, path)
            assert r.json()["detail"]["code"] == "client_not_found"
        ids = [x["org_id"] for x in (await c.get("/partner/clients")).json()["clients"]]
        assert ids == [ca]
    assert await _sql(db, "SELECT 1 FROM admin_audit_log WHERE target_id = :c", {"c": cb}) == []


async def test_list_and_detail_fields(db):  # noqa: F811
    pa, ua, ca, *_ = await _world(db)
    now = datetime.now(UTC)
    await _sql(db, "INSERT INTO ledger_grants (organization_id, unit, amount, remaining, source, expires_at) "
                   "VALUES (:o, 'min', 50, 50, 'trial', :e)", {"o": ca, "e": now + timedelta(days=5)})
    await _usage(db, ca, 4, now - timedelta(days=2))
    await _usage(db, ca, 100, now - timedelta(days=45))  # outside 30 days
    async with _http(_user(ua, pa)) as c:
        row = (await c.get("/partner/clients")).json()["clients"][0]
        assert row["email"].endswith("a@client.test") and row["name"] == "Acme"
        assert row["billing_status"] == "trialing" and row["minutes_used_30d"] == 4
        assert row["agent_count"] == 0 and row["trial_ends_at"] is not None
        d = (await c.get(f"/partner/clients/{ca}")).json()
        assert d["org_id"] == ca and d["minutes_available"] == 50 and "plan_name" in d


async def test_usage_matches_ledger(db):  # noqa: F811
    pa, ua, ca, *_ = await _world(db)
    d1, d2 = datetime(2026, 11, 3, 10, tzinfo=UTC), datetime(2026, 11, 4, 23, 59, tzinfo=UTC)
    for m, at in ((2.5, d1), (1.5, d1), (7, d2), (9, datetime(2026, 11, 5, 0, 0, tzinfo=UTC))):
        await _usage(db, ca, m, at)
    async with _http(_user(ua, pa)) as c:
        r = await c.get(f"/partner/clients/{ca}/usage", params={"from": "2026-11-03", "to": "2026-11-04"})
        body = r.json()
        assert r.status_code == 200
        assert [(x["date"], x["minutes_used"], x["runs"]) for x in body["days"]] == [
            ("2026-11-03", 4.0, 2), ("2026-11-04", 7.0, 1)]
        assert body["total_minutes_used"] == 11 and body["total_runs"] == 3
        # ledger ground truth for the same window
        truth = await _sql(db, "SELECT -sum(amount) FROM ledger_entries WHERE organization_id = :o "
                               "AND account = 'wallet' AND created_at >= '2026-11-03' "
                               "AND created_at < '2026-11-05'", {"o": ca})
        assert float(truth[0][0]) == body["total_minutes_used"]
        bad = await c.get(f"/partner/clients/{ca}/usage", params={"from": "2026-11-05", "to": "2026-11-03"})
        assert bad.status_code == 422


async def test_act_as_start_audited(db):  # noqa: F811
    pa, ua, ca, *_ = await _world(db)
    async with _http(_user(ua, pa)) as c:
        r = await c.post(f"/partner/clients/{ca}/act-as/start")
    assert r.status_code == 200
    assert r.json()["client_org_id"] == ca and r.json()["display_name"] == "Acme"
    assert r.json()["header"] == "X-Act-As-Org"
    rows = await _sql(db, "SELECT actor_user_id, actor_role, target_type, target_id, organization_id "
                          "FROM admin_audit_log WHERE action = 'partner.act_as.start' AND target_id = :c",
                      {"c": ca})
    assert [tuple(r) for r in rows] == [(ua, "partner_admin", "organization", ca, ca)]


async def test_non_partner_admin_403(db):  # noqa: F811
    pa, ua, ca, *_ = await _world(db)
    cust_user = await _client_user(db, ca, "x@client.test")
    for usr in (_user(ua, pa, role="normal_user"), _user(cust_user, ca), _user(ua, pa, acting=True)):
        async with _http(usr) as c:
            for method, path in (("GET", "/partner/clients"), ("GET", f"/partner/clients/{ca}"),
                                 ("GET", f"/partner/clients/{ca}/usage"),
                                 ("POST", f"/partner/clients/{ca}/act-as/start")):
                r = await c.request(method, path)
                assert r.status_code == 403, (usr, path)
