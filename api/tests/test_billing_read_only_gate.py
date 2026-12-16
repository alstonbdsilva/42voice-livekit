"""Read-only write gate (billing slice 13): real Postgres."""

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi import Depends, FastAPI
from fastapi.routing import APIRoute
from sqlalchemy import text

import api.services.billing.access as access_mod
from api.db.db_client import DBClient
from api.routes.main import router as main_router
from api.services.auth.depends import get_user
from api.services.billing.access import require_billing_write


@pytest.fixture
async def db(test_engine, monkeypatch):
    client = DBClient()
    monkeypatch.setattr(access_mod, "db_client", client)
    yield client
    await client.engine.dispose()


def _flag(monkeypatch, on):
    async def f():
        return on

    monkeypatch.setattr(access_mod, "read_only_enforced", f)


async def _org(db, org_type="customer"):
    tag = uuid.uuid4().hex[:10]
    user, _ = await db.get_or_create_user_by_provider_id(f"u-{tag}")
    org, _ = await db.get_or_create_organization_by_provider_id(f"org-{tag}", user.id)
    async with db.async_session() as s:
        await s.execute(
            text("UPDATE organizations SET org_type = :t WHERE id = :o"),
            {"t": org_type, "o": org.id},
        )
        await s.commit()
    await db.ensure_billing_account(org.id)
    return org.id


def _client(org_id, superuser=False):
    app = FastAPI()

    @app.post("/w", dependencies=[Depends(require_billing_write)])
    async def w():
        return {"ok": True}

    @app.get("/r")
    async def r():
        return {"ok": True}

    user = SimpleNamespace(id=1, selected_organization_id=org_id, is_superuser=superuser)
    app.dependency_overrides[get_user] = lambda: user
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_read_only_org_blocked_on_write_allowed_on_read(db, monkeypatch):
    _flag(monkeypatch, True)
    org = await _org(db)  # no lots, never paid -> read_only
    assert (await db.get_billing_state(org))["status"] == "read_only"
    async with _client(org) as c:
        res = await c.post("/w")
        assert res.status_code == 402
        assert res.json()["detail"]["code"] == "billing_read_only"
        assert (await c.get("/r")).status_code == 200


async def test_paid_org_at_zero_minutes_can_edit(db, monkeypatch):
    _flag(monkeypatch, True)
    org = await _org(db)
    await db.grant_minutes(
        org, 5, "pack", f"k-{uuid.uuid4().hex}", datetime.now(UTC) - timedelta(days=1)
    )
    state = await db.get_billing_state(org)
    if not state["has_paid"]:  # pick the real paid source name
        pytest.fail(f"source not counted as paid: {state}")
    async with _client(org) as c:
        assert (await c.post("/w")).status_code == 200


async def test_flag_off_never_blocks(db, monkeypatch):
    _flag(monkeypatch, False)
    org = await _org(db)
    async with _client(org) as c:
        assert (await c.post("/w")).status_code == 200


async def test_superuser_and_partner_org_never_blocked(db, monkeypatch):
    _flag(monkeypatch, True)
    org = await _org(db)
    async with _client(org, superuser=True) as c:
        assert (await c.post("/w")).status_code == 200
    partner = await _org(db, org_type="partner")
    async with _client(partner) as c:
        assert (await c.post("/w")).status_code == 200


async def test_billing_routes_allowed_while_read_only(db, monkeypatch):
    _flag(monkeypatch, True)
    for r in main_router.routes:
        if isinstance(r, APIRoute) and r.path.startswith("/billing") and "POST" in r.methods:
            assert not _gated(r), r.path


def _gated(route):
    todo = list(route.dependant.dependencies)
    while todo:
        d = todo.pop()
        if d.call is require_billing_write:
            return True
        todo.extend(d.dependencies)
    return False


# Non-GET/DELETE routes deliberately NOT gated. A new write route must either
# take require_billing_write or be added here with a reason.
ALLOW_PREFIXES = (
    "/auth",  # login/signup/profile
    "/billing",  # must stay usable to pay
    "/plans",  # legacy purchase flow
    "/superuser",  # super admin only
    "/developer",  # platform developer only
    "/partner",  # partner org management
    "/public",  # unauthenticated embeds/agents
    "/telephony",  # provider webhooks and runs: gated by the run gate
    "/email",
    "/calendar",  # runtime booking
    "/s3",
    "/turn",
    "/webrtc",
    "/workflow/{workflow_id}/text-chat",  # run gate (slice 5)
)
ALLOW_EXACT = {
    ("POST", "/organizations/usage/mps-credits/purchase-url"),  # buying credits

    ("POST", "/workflow/{workflow_id}/validate"),
    ("POST", "/workflow/{workflow_id}/runs"),  # run gate
    ("POST", "/campaign/{campaign_id}/pause"),
    ("POST", "/campaign/{campaign_id}/stop"),
    ("POST", "/knowledge-base/search"),
    ("POST", "/tools/{tool_uuid}/test"),
    ("POST", "/workflow-recordings/transcribe"),
    ("PUT", "/organizations/preferences"),
    ("PUT", "/user/configurations/user"),
    ("PUT", "/user/onboarding-state"),
    ("POST", "/organizations/telephony-configs/{config_id}/set-default-outbound"),
    ("POST", "/organizations/telephony-configs/{config_id}/phone-numbers/{phone_number_id}/set-default-caller"),
}


def test_every_write_route_is_gated_or_allowlisted():
    missing = []
    for r in main_router.routes:
        if not isinstance(r, APIRoute):
            continue
        for m in r.methods & {"POST", "PUT", "PATCH"}:
            if _gated(r) or r.path.startswith(ALLOW_PREFIXES) or (m, r.path) in ALLOW_EXACT:
                continue
            missing.append((m, r.path))
    assert not missing, f"ungated write routes: {sorted(missing)}"
