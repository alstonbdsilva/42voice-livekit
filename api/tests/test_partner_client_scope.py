"""Slice 4 (D15): a client in its own org sees the whole org; a client still
inside a partner org sees only its own rows; nobody sees past organization_id."""

import uuid
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from api.db import db_client
from api.db.models import FolderModel, OrganizationModel, UserModel, WorkflowModel
from api.routes import folder as folder_routes
from api.routes.calendar import _can_access
from api.services.auth.depends import ActingInOrganization, get_user
from api.services.auth.scope import user_id_scope
from api.services.dashboard.scope import get_dashboard_scope


@pytest.fixture
async def world():
    s = uuid.uuid4().hex[:8]
    async with db_client.async_session() as session:
        partner_admin = UserModel(provider_id=f"pa-{s}", role="partner_admin")
        legacy_client = UserModel(provider_id=f"lc-{s}", role="normal_user")
        own_client = UserModel(provider_id=f"oc-{s}", role="normal_user")
        session.add_all([partner_admin, legacy_client, own_client])
        await session.flush()
        partner_org = OrganizationModel(provider_id=f"po-{s}", org_type="partner")
        session.add(partner_org)
        await session.flush()
        client_org = OrganizationModel(
            provider_id=f"co-{s}", org_type="customer",
            created_by_user_id=own_client.id, partner_org_id=partner_org.id,
        )
        session.add(client_org)
        await session.flush()
        partner_admin.selected_organization_id = partner_org.id
        legacy_client.selected_organization_id = partner_org.id
        own_client.selected_organization_id = client_org.id
        ids = (partner_admin.id, legacy_client.id, own_client.id, partner_org.id, client_org.id)
        await session.commit()
        pa_id, lc_id, oc_id, po_id, co_id = ids
    w = SimpleNamespace(
        pa=SimpleNamespace(id=pa_id, role="partner_admin", is_superuser=False,
                           selected_organization_id=po_id),
        legacy=SimpleNamespace(id=lc_id, role="normal_user", is_superuser=False,
                               selected_organization_id=po_id),
        client=SimpleNamespace(id=oc_id, role="normal_user", is_superuser=False,
                               selected_organization_id=co_id),
        partner_org=po_id, client_org=co_id,
    )

    async def wf(name, user, org, folder_id=None):
        created = await db_client.create_workflow(name, {"nodes": [], "edges": []}, user.id, org)
        if folder_id:
            async with db_client.async_session() as session:
                row = await session.get(WorkflowModel, created.id)
                row.folder_id = folder_id
                await session.commit()
        return created.id

    async with db_client.async_session() as session:
        folder = FolderModel(name=f"built-by-partner-{s}", organization_id=w.client_org)
        session.add(folder)
        await session.flush()
        w.folder = folder.id
        await session.commit()

    # Partner built an agent inside the client org (acting as the client).
    w.partner_built = await wf("partner built", w.pa, w.client_org, w.folder)
    w.client_own = await wf("client own", w.client, w.client_org)
    # Legacy layout: partner org holds the partner's and a client's agents.
    w.partner_own = await wf("partner own", w.pa, w.partner_org)
    w.legacy_own = await wf("legacy own", w.legacy, w.partner_org)
    return w


async def _visible(user):
    rows = await db_client.get_all_workflows_for_listing(
        organization_id=user.selected_organization_id, user_id=await user_id_scope(user)
    )
    return {r.id for r in rows}


async def test_client_in_own_org_sees_partner_built_agent(world):
    assert await user_id_scope(world.client) is None
    assert await _visible(world.client) == {world.partner_built, world.client_own}


async def test_client_left_in_partner_org_sees_only_own_rows(world):
    assert await user_id_scope(world.legacy) == world.legacy.id
    assert await _visible(world.legacy) == {world.legacy_own}


async def test_partner_acting_in_client_org_sees_whole_client_org_only(world):
    acting = ActingInOrganization(world.pa, world.client_org)
    assert await user_id_scope(acting) is None
    assert await _visible(acting) == {world.partner_built, world.client_own}
    # Home org view is unchanged and never includes client-org agents.
    assert await _visible(world.pa) == {world.partner_own, world.legacy_own}


async def test_fails_closed_for_missing_org_and_ignores_admins():
    lost = SimpleNamespace(id=42, role="normal_user", is_superuser=False,
                           selected_organization_id=None)
    gone = SimpleNamespace(id=43, role="normal_user", is_superuser=False,
                           selected_organization_id=2_000_000_000)
    admin = SimpleNamespace(id=1, role="superadmin", is_superuser=True,
                            selected_organization_id=None)
    assert await user_id_scope(lost) == 42
    assert await user_id_scope(gone) == 43
    assert await user_id_scope(admin) is None


async def test_dashboard_scope_follows_the_same_rule(world):
    assert tuple(await get_dashboard_scope(world.client)) == ("client", world.client_org, None)
    assert tuple(await get_dashboard_scope(world.legacy)) == (
        "client", world.partner_org, world.legacy.id)
    assert tuple(await get_dashboard_scope(world.pa)) == ("partner", world.partner_org, None)
    unknown = SimpleNamespace(id=9, role=None, is_superuser=False,
                              selected_organization_id=world.client_org)
    assert (await get_dashboard_scope(unknown)).user_id == 9


async def test_calendar_whole_org_client_never_crosses_orgs(world):
    scope = await get_dashboard_scope(world.client)
    apt = lambda org, uid: SimpleNamespace(organization_id=org, user_id=uid)  # noqa: E731
    assert _can_access(apt(world.client_org, world.pa.id), scope)
    assert not _can_access(apt(world.partner_org, world.client.id), scope)
    assert not _can_access(apt(None, None), scope)


async def test_folder_route_lists_partner_built_folder_for_client_only(world):
    async def folders(user):
        app = FastAPI()
        app.include_router(folder_routes.router, prefix="/api/v1")
        app.dependency_overrides[get_user] = lambda: user
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as http:
            return {f["id"] for f in (await http.get("/api/v1/folder/")).json()}

    assert world.folder in await folders(world.client)
    assert world.folder not in await folders(world.legacy)
    assert world.folder not in await folders(world.pa)
