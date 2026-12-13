"""Partner slice 9: partner commission routes against real Postgres."""

import uuid
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

import api.routes.partner_commission as mod
import api.services.commission.engine as engine_mod
from api.services.auth.depends import ActingInOrganization, get_user
from api.tests.test_commission_engine import DEC, _org, _pay, _sql, db  # noqa: F401


@pytest.fixture(autouse=True)
async def _patch_routes(db, monkeypatch):  # noqa: F811
    monkeypatch.setattr(mod, "db_client", db)


async def _new_user(db):
    return (await _sql(db, "INSERT INTO users (provider_id) VALUES (:p) RETURNING id",
                       {"p": f"u-{uuid.uuid4().hex}"}))[0][0]


async def _partner_with_admin(db, clients=1):
    p = await _org(db, "partner")
    uid = await _new_user(db)
    await _sql(db, "UPDATE organizations SET created_by_user_id = :u WHERE id = :p", {"u": uid, "p": p})
    kids = [await _org(db, partner=p) for _ in range(clients)]
    return p, uid, kids


def _user(uid, org, role="partner_admin", acting=False):
    u = SimpleNamespace(id=uid, role=role, is_superuser=False, selected_organization_id=org)
    return ActingInOrganization(u, org) if acting else u


def _http(user):
    app = FastAPI()
    app.include_router(mod.router)
    app.dependency_overrides[get_user] = lambda: user
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_partner_sees_only_own_statements_and_lines(db):  # noqa: F811
    pa, ua, (ca,) = await _partner_with_admin(db)
    pb, _, (cb,) = await _partner_with_admin(db)
    await _pay(db, ca, 10000)
    await _pay(db, cb, 50000)
    sa = await engine_mod.close(pa, "2026-11", actor=1, now=DEC)
    sb = await engine_mod.close(pb, "2026-11", actor=1, now=DEC)

    async with _http(_user(ua, pa)) as c:
        r = await c.get("/partner/commission/statements")
        assert [s["id"] for s in r.json()["statements"]] == [sa.id]
        r = await c.get(f"/partner/commission/statements/{sa.id}")
        body = r.json()
        assert r.status_code == 200 and [l["client_org_id"] for l in body["lines"]] == [ca]
        assert body["lines"][0]["commission_minor"] == 1500
        assert (await c.get(f"/partner/commission/statements/{sb.id}")).status_code == 404
        assert (await c.get(f"/partner/commission/statements/{sb.id}/export.csv")).status_code == 404
        r = await c.get(f"/partner/commission/statements/{sa.id}/export.csv")
        assert r.status_code == 200 and r.text.splitlines()[1].split(",")[1:3] == [str(ca), "earn"]


async def test_other_roles_and_acting_are_403(db):  # noqa: F811
    p, u, _ = await _partner_with_admin(db)
    other_admin = await _new_user(db)
    customer_org = await _org(db)
    users = [
        _user(u, p, role="normal_user"),
        _user(u, customer_org),  # partner_admin role but home org is a customer org
        _user(other_admin, p),  # not the org's admin
        _user(u, p, acting=True),
    ]
    for usr in users:
        async with _http(usr) as c:
            for path in ("/partner/commission/summary", "/partner/commission/statements"):
                r = await c.get(path)
                assert r.status_code == 403, (usr, path)
                assert r.json()["detail"]["code"] == "partner_admin_required"


async def test_preview_equals_close(db):  # noqa: F811
    p, u, (a, b) = await _partner_with_admin(db, 2)
    await _pay(db, a, 100000)
    await _pay(db, b, 11000000, currency="INR", kind="pack")
    async with _http(_user(u, p)) as c:
        prev = (await c.get("/partner/commission/summary", params={"period": "2026-11"})).json()
        assert (await c.get("/partner/commission/summary", params={"period": "bad"})).status_code == 422
        assert (await c.get("/partner/commission/summary")).status_code == 200  # current month
        st = await engine_mod.close(p, "2026-11", actor=1, now=DEC)
        det = (await c.get(f"/partner/commission/statements/{st.id}")).json()
    for k in ("tier_name", "revenue_gbp_minor", "package_rate_bps", "topup_rate_bps", "totals"):
        assert prev[k] == det[k]
    assert sorted(l["commission_minor"] for l in prev["lines"]) == sorted(
        l["commission_minor"] for l in det["lines"]
    )
