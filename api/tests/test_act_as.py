"""Partner slice 2: act-as resolver (partner-design.md 3.2-3.4, 3.6). Real Postgres."""

import random
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.routing import APIRoute, APIWebSocketRoute
from sqlalchemy import text
from starlette.websockets import WebSocket

import api.services.auth.act_as as act_as
import api.services.auth.depends as depends
import api.services.billing.access as access_mod
from api.db.billing_ledger_client import BillingLedgerClient
from api.db.db_client import DBClient
from api.routes.main import router as main_router
from api.services import quota_service
from api.services.auth.depends import get_user, get_user_ws
from api.services.billing.access import require_billing_write
from api.services.plans import wallet
from api.utils.auth import create_jwt_token

FUTURE = datetime.now(UTC) + timedelta(days=30)


@pytest.fixture
async def db(test_engine, monkeypatch):
    client = DBClient()
    for mod in (depends, act_as, access_mod):
        monkeypatch.setattr(mod, "db_client", client)
    monkeypatch.setattr(depends, "AUTH_PROVIDER", "local")
    monkeypatch.setattr(depends, "ensure_organization_bootstrapped", AsyncMock())
    yield client
    await client.engine.dispose()


async def _sql(db, q, **p):
    async with db.async_session() as s:
        r = await s.execute(text(q), p)
        await s.commit()
        return r


async def _org(db, org_type="customer", partner=None, active=True):
    tag = uuid.uuid4().hex[:10]
    owner, _ = await db.get_or_create_user_by_provider_id(f"o-{tag}")
    org, _ = await db.get_or_create_organization_by_provider_id(f"org-{tag}", owner.id)
    await _sql(
        db,
        "UPDATE organizations SET org_type=:t, partner_org_id=:p, is_active=:a,"
        " partner_linked_at = CASE WHEN CAST(:p AS INT) IS NULL THEN NULL ELSE now() END"
        " WHERE id=:o",
        t=org_type, p=partner, a=active, o=org.id,
    )
    await db.ensure_billing_account(org.id)
    return org.id


async def _user(db, org_id, role="partner_admin", superuser=False):
    tag = uuid.uuid4().hex[:10]
    u, _ = await db.get_or_create_user_by_provider_id(f"u-{tag}")
    await _sql(
        db,
        "UPDATE users SET role=:r, is_superuser=:s, selected_organization_id=:o,"
        " email=:e WHERE id=:u",
        r=role, s=superuser, o=org_id, e=f"{tag}@x.test", u=u.id,
    )
    return await db.get_user_by_id(u.id)


@pytest.fixture
async def world(db):
    partner = await _org(db, "partner")
    client = await _org(db, partner=partner)
    other_partner = await _org(db, "partner")
    other_client = await _org(db, partner=other_partner)
    return SimpleNamespace(
        partner=partner,
        client=client,
        other_client=other_client,
        unlinked=await _org(db),
        disabled_client=await _org(db, partner=partner, active=False),
        admin=await _user(db, partner),
    )


async def _audits(db, org_id):
    r = await _sql(
        db,
        "SELECT actor_user_id, actor_role, target_type, organization_id, after"
        " FROM admin_audit_log WHERE action='partner.act_as' AND target_id=:o",
        o=org_id,
    )
    return r.all()


def _app():
    app = FastAPI()

    def out(user):
        return {"org": user.selected_organization_id, "acting": getattr(user, "is_acting", False)}

    @app.get("/api/v1/workflow/fetch")
    async def fetch(user=Depends(get_user)):
        return out(user)

    # Two dependencies on get_user (direct + via the gate): one audit row.
    @app.post("/api/v1/workflow/create/definition", dependencies=[Depends(require_billing_write)])
    async def create(user=Depends(get_user)):
        return out(user)

    @app.post("/api/v1/campaign/{campaign_id}/start")
    async def campaign_start(campaign_id: int, user=Depends(get_user)):
        return out(user)

    @app.get("/api/v1/billing/state")
    async def billing(user=Depends(get_user)):
        return out(user)

    @app.post("/api/v1/user/api-keys")
    async def api_keys(user=Depends(get_user)):
        return out(user)

    @app.get("/api/v1/auth/me")
    async def me(user=Depends(get_user)):
        return out(user)

    @app.post("/api/v1/workflow/brand-new-route")  # not allowlisted
    async def new_route(user=Depends(get_user)):
        return out(user)

    @app.post("/api/v1/workflow/{workflow_id}/runs")
    async def run(workflow_id: int, user=Depends(get_user)):
        # Same call as telephony.initiate-call / campaign start.
        r = await quota_service.authorize_workflow_run_start(
            workflow_id=workflow_id,
            organization_id=user.selected_organization_id,
            workflow_run_id=random.randint(1, 2_000_000_000),
            actor_user=user,
        )
        return {"has_quota": r.has_quota, **out(user)}

    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def _h(user, org=None):
    h = {"Authorization": f"Bearer {create_jwt_token(user.id, user.email)}"}
    if org is not None:
        h["X-Act-As-Org"] = str(org)
    return h


# --- checks 1-6 ----------------------------------------------------------


async def test_no_header_is_unchanged(db, world):
    async with _app() as c:
        r = await c.post("/api/v1/workflow/create/definition", headers=_h(world.admin))
    assert r.json() == {"org": world.partner, "acting": False}
    assert await _audits(db, world.partner) == []


async def test_check1_api_key_cannot_act_as(db, world, monkeypatch):
    monkeypatch.setattr(depends, "_handle_api_key_auth", AsyncMock(return_value=world.admin))
    async with _app() as c:
        r = await c.get(
            "/api/v1/workflow/fetch",
            headers={"X-API-Key": "k", "X-Act-As-Org": str(world.client)},
        )
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "act_as_not_allowed"


@pytest.mark.parametrize("kind", ["normal", "superuser", "partner_admin_in_customer_org"])
async def test_check2_only_partner_admins_of_partner_orgs(db, world, kind):
    if kind == "normal":
        user = await _user(db, world.partner, role="normal_user")
    elif kind == "superuser":
        user = await _user(db, world.partner, role="superadmin", superuser=True)
    else:
        user = await _user(db, world.unlinked)
    async with _app() as c:
        r = await c.get("/api/v1/workflow/fetch", headers=_h(user, world.client))
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "act_as_not_allowed"


async def test_check2_disabled_partner_org_is_blocked(db, world):
    await _sql(db, "UPDATE organizations SET is_active=false WHERE id=:o", o=world.partner)
    async with _app() as c:
        r = await c.get("/api/v1/workflow/fetch", headers=_h(world.admin, world.client))
    assert r.status_code == 403


@pytest.mark.parametrize(
    "method,path", [("GET", "/billing/state"), ("POST", "/user/api-keys"),
                    ("POST", "/workflow/brand-new-route")]
)
async def test_check3_route_not_on_allowlist(db, world, method, path):
    async with _app() as c:
        r = await c.request(method, "/api/v1" + path, headers=_h(world.admin, world.client))
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "act_as_not_allowed"
    assert await _audits(db, world.client) == []


async def test_header_ignored_on_identity_routes(db, world):
    async with _app() as c:
        r = await c.get("/api/v1/auth/me", headers=_h(world.admin, world.client))
    assert r.json() == {"org": world.partner, "acting": False}


@pytest.mark.parametrize("target", ["other_client", "unlinked", "partner", "missing", "garbage"])
async def test_check4_foreign_or_missing_org_is_404(db, world, target):
    org = {"missing": 2_000_000_000, "garbage": "abc"}.get(target) or getattr(world, target)
    async with _app() as c:
        r = await c.post("/api/v1/workflow/create/definition", headers=_h(world.admin, org))
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "organization_not_found"


async def test_check4_disabled_client_is_403(db, world):
    async with _app() as c:
        r = await c.get("/api/v1/workflow/fetch", headers=_h(world.admin, world.disabled_client))
    assert r.status_code == 403


async def test_check5_6_read_is_scoped_and_not_audited(db, world):
    async with _app() as c:
        r = await c.get("/api/v1/workflow/fetch", headers=_h(world.admin, world.client))
    assert r.json() == {"org": world.client, "acting": True}
    assert await _audits(db, world.client) == []


async def test_check5_6_write_writes_exactly_one_audit_row(db, world):
    async with _app() as c:
        r = await c.post("/api/v1/workflow/create/definition", headers=_h(world.admin, world.client))
        r2 = await c.post("/api/v1/campaign/7/start", headers=_h(world.admin, world.client))
    assert r.json() == {"org": world.client, "acting": True}
    assert r2.json()["org"] == world.client  # D4: campaign writes allowed
    rows = await _audits(db, world.client)
    assert len(rows) == 2
    actor, role, ttype, org, after = rows[0]
    assert (actor, role, ttype, org) == (world.admin.id, "partner_admin", "organization", world.client)
    routes = sorted(a[4]["route"] for a in rows)
    assert routes == ["/campaign/{campaign_id}/start", "/workflow/create/definition"]


async def test_resolver_returns_wrapper_with_partner_attrs(db, world):
    acting = await act_as.resolve_act_as(
        world.admin, str(world.client), "GET", "/workflow/fetch", via_api_key=False
    )
    assert acting.selected_organization_id == world.client
    assert acting.acting_partner_org_id == world.partner
    assert acting.is_acting is True and acting.id == world.admin.id


# --- WebSocket ------------------------------------------------------------


def _ws(query: str):
    sent = []

    async def receive():
        return {"type": "websocket.connect"}

    async def send(msg):
        sent.append(msg)

    scope = {
        "type": "websocket", "path": "/api/v1/ws/signaling/1/2", "query_string": query.encode(),
        "headers": [], "client": ("10.0.0.1", 1), "server": ("t", 80), "scheme": "ws",
        "route": SimpleNamespace(path="/api/v1/ws/signaling/{workflow_id}/{workflow_run_id}"),
    }
    return WebSocket(scope, receive, send), sent


async def test_ws_act_as_via_query(db, world):
    token = create_jwt_token(world.admin.id, world.admin.email)
    ws, _ = _ws(f"token={token}&act_as_org={world.client}")
    user = await get_user_ws(ws, token=token, api_key=None)
    assert user.selected_organization_id == world.client
    assert len(await _audits(db, world.client)) == 1  # WS starts calls: audited

    ws, sent = _ws(f"token={token}&act_as_org={world.other_client}")
    with pytest.raises(HTTPException) as e:
        await get_user_ws(ws, token=token, api_key=None)
    assert e.value.status_code == 404
    assert sent[-1]["type"] == "websocket.close"


async def test_ws_api_key_cannot_act_as(db, world, monkeypatch):
    monkeypatch.setattr(depends, "_handle_api_key_auth", AsyncMock(return_value=world.admin))
    ws, _ = _ws(f"api_key=k&act_as_org={world.client}")
    with pytest.raises(HTTPException) as e:
        await get_user_ws(ws, token=None, api_key="k")
    assert e.value.status_code == 403


async def test_admin_dependencies_never_act_as(db, world):
    # get_superuser/get_admin_user call get_user without a request.
    user = await depends.get_admin_user(f"Bearer {create_jwt_token(world.admin.id, world.admin.email)}", None)
    assert user.selected_organization_id == world.partner


# --- billing (3.4) --------------------------------------------------------


async def test_read_only_client_gives_partner_the_same_402(db, world, monkeypatch):
    monkeypatch.setattr(access_mod, "read_only_enforced", AsyncMock(return_value=True))
    assert (await db.get_billing_state(world.client))["status"] == "read_only"
    async with _app() as c:
        r = await c.post("/api/v1/workflow/create/definition", headers=_h(world.admin, world.client))
    assert r.status_code == 402
    assert r.json()["detail"]["code"] == "billing_read_only"


class _QuotaFacade(BillingLedgerClient):
    """Real ledger; stubs for the workflow lookups the gate makes."""

    async def get_wallet(self, org_id):
        return {"minutes_remaining": 0, "has_purchased": False}

    async def get_workflow(self, workflow_id, organization_id=None):
        return SimpleNamespace(id=workflow_id, user_id=1, workflow_configurations={"max_call_duration": 300})

    async def get_user_by_id(self, uid):
        return SimpleNamespace(id=uid, is_superuser=False)

    async def get_workflow_run(self, run_id, organization_id=None):
        return SimpleNamespace(id=run_id, workflow_id=10, definition=None)

    async def is_user_member_of_organization(self, user_id, organization_id):
        return False  # the partner is never a member of the client org


def _patch_quota(monkeypatch):
    facade = _QuotaFacade()
    for mod in (wallet, quota_service):
        monkeypatch.setattr(mod, "db_client", facade)
        monkeypatch.setattr(mod, "ledger_reads_enabled", AsyncMock(return_value=True))
    monkeypatch.setattr(quota_service, "DEPLOYMENT_MODE", "oss")
    monkeypatch.setattr(quota_service, "record_blocked_call", AsyncMock())
    monkeypatch.setattr(
        quota_service, "get_effective_ai_model_configuration_for_workflow", AsyncMock(return_value={})
    )
    return facade


async def test_run_on_client_agent_debits_client_not_partner(db, world, monkeypatch):
    facade = _patch_quota(monkeypatch)
    for org in (world.client, world.partner):
        await db.grant_minutes(org, 10, "pack", f"g:{org}:{uuid.uuid4().hex}", FUTURE)
    async with _app() as c:
        r = await c.post("/api/v1/workflow/10/runs", headers=_h(world.admin, world.client))
    assert r.json()["has_quota"] and r.json()["org"] == world.client
    assert (await db.get_billing_state(world.client))["available"] == 5  # 5-min hold
    assert (await db.get_billing_state(world.partner))["available"] == 10
    await facade.engine.dispose()


async def test_acting_actor_is_only_trusted_for_its_own_client_org(db, world, monkeypatch):
    facade = _patch_quota(monkeypatch)
    acting = await act_as.resolve_act_as(
        world.admin, str(world.client), "GET", "/workflow/fetch", via_api_key=False
    )
    r = await quota_service.authorize_workflow_run_start(
        workflow_id=10, organization_id=world.other_client, workflow_run_id=None,
        actor_user=acting, reserve=False,
    )
    assert not r.has_quota and r.error_code == "workflow_not_found"
    await facade.engine.dispose()


# --- route snapshot (3.3) -------------------------------------------------


def _depends_on(route, fn):
    todo = list(route.dependant.dependencies)
    while todo:
        d = todo.pop()
        if d.call is fn:
            return True
        todo.extend(d.dependencies)
    return False


def _real_routes():
    pairs = set()
    for r in main_router.routes:
        if isinstance(r, APIRoute) and _depends_on(r, get_user):
            pairs |= {(m, r.path) for m in r.methods}
        elif isinstance(r, APIWebSocketRoute) and _depends_on(r, get_user_ws):
            pairs.add((act_as.WS, r.path))
    return pairs


def test_api_prefix_matches_app():
    from api.app import API_PREFIX

    assert API_PREFIX == act_as._API_PREFIX


def test_allowlist_entries_are_real_authenticated_routes():
    stale = act_as.ACT_AS_ROUTES - _real_routes()
    assert not stale, f"allowlisted but no such get_user route: {sorted(stale)}"


FORBIDDEN = ("/billing", "/plans", "/user/api-keys", "/user/service-keys", "/user/onboarding",
             "/superuser", "/partner", "/email", "/calendar-connections", "/auth",
             "/organizations/langfuse", "/organizations/billing", "/organizations/usage/mps")


def test_allowlist_never_covers_excluded_surfaces():
    bad = {(m, p) for m, p in act_as.ACT_AS_ROUTES if p.startswith(FORBIDDEN)}
    # org settings / model configuration / user config: reads only
    bad |= {(m, p) for m, p in act_as.ACT_AS_ROUTES
            if m != "GET" and (p.startswith("/user") or p in {
                "/organizations/preferences", "/organizations/model-configurations/v2",
                "/organizations/model-configurations/v2/migrate"})}
    assert not bad, sorted(bad)


# Snapshot: changing the act-as surface must be a deliberate edit here too.
EXPECTED_COUNT = 123


def test_allowlist_snapshot():
    assert len(act_as.ACT_AS_ROUTES) == EXPECTED_COUNT, sorted(act_as.ACT_AS_ROUTES)
    unlisted = _real_routes() - act_as.ACT_AS_ROUTES
    # Every real route not on the list is denied when the header is present.
    assert ("GET", "/billing/state") in unlisted and ("POST", "/user/api-keys") in unlisted
