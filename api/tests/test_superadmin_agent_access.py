"""A super admin can open and edit any agent; nobody else gains cross-organization access."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from api.routes import superuser
from api.services.auth import depends
from api.services.auth.depends import ActingInOrganization, get_user_for_workflow


def user(**kw):
    base = dict(id=1, provider_id="p1", role="normal_user", is_superuser=False, selected_organization_id=1)
    base.update(kw)
    return SimpleNamespace(**base)


def db(agent_org):
    client = MagicMock()
    client.get_workflow_organization_id = AsyncMock(return_value=agent_org)
    return client


async def resolve(who, agent_org, workflow_id=8):
    with patch.object(depends, "db_client", db(agent_org)):
        return await get_user_for_workflow(workflow_id, user=who)


async def test_super_admin_is_scoped_to_the_agents_own_organization():
    admin = user(id=1, role="superadmin", is_superuser=True, selected_organization_id=1)
    acting = await resolve(admin, agent_org=3)

    assert isinstance(acting, ActingInOrganization)
    # Every org-scoped lookup for this agent now resolves in the agent's org...
    assert acting.selected_organization_id == 3
    # ...while the person is still the same super admin.
    assert (acting.id, acting.provider_id, acting.role, acting.is_superuser) == (1, "p1", "superadmin", True)
    # The real user object is not modified.
    assert admin.selected_organization_id == 1


async def test_super_admin_in_their_own_organization_is_unchanged():
    admin = user(role="superadmin", is_superuser=True, selected_organization_id=3)
    assert await resolve(admin, agent_org=3) is admin


async def test_unknown_agent_falls_through_so_the_route_can_return_404():
    admin = user(role="superadmin", is_superuser=True)
    assert await resolve(admin, agent_org=None) is admin


async def test_partner_admins_and_clients_stay_in_their_own_organization():
    for role in ("partner_admin", "normal_user"):
        who = user(role=role, selected_organization_id=2)
        result = await resolve(who, agent_org=3)
        assert result is who
        assert result.selected_organization_id == 2


async def test_non_superuser_never_triggers_the_cross_organization_lookup():
    who = user(role="partner_admin")
    client = db(3)
    with patch.object(depends, "db_client", client):
        await get_user_for_workflow(8, user=who)
    client.get_workflow_organization_id.assert_not_called()


def test_the_workflow_routes_use_the_scoped_dependency():
    """Every route with a {workflow_id} path that reads org-scoped data must use it."""
    from api.routes.workflow import router

    expected = {
        "/workflow/fetch/{workflow_id}",
        "/workflow/{workflow_id}",
        "/workflow/{workflow_id}/publish",
        "/workflow/{workflow_id}/create-draft",
        "/workflow/{workflow_id}/versions",
        "/workflow/{workflow_id}/runs",
        "/workflow/{workflow_id}/runs/{run_id}",
        "/workflow/{workflow_id}/validate",
        "/workflow/{workflow_id}/status",
    }
    covered = set()
    for route in router.routes:
        calls = {d.call for d in route.dependant.dependencies}
        if route.path in expected and get_user_for_workflow in calls:
            covered.add(route.path)
    assert covered == expected


async def test_agents_list_passes_search_and_paging_through():
    client = MagicMock()
    client.list_agents_for_superadmin = AsyncMock(
        return_value={
            "total": 1,
            "agents": [
                {
                    "id": 7,
                    "name": "Lead Qualification",
                    "status": "active",
                    "organization_id": 3,
                    "partner_label": "Lokesh Tarini",
                    "owner_user_id": 4,
                    "owner_email": "owner@x.com",
                    "created_at": None,
                    "total_runs": 3,
                    "last_run_at": None,
                }
            ],
        }
    )
    with patch.object(superuser, "db_client", client):
        result = await superuser.list_all_agents(q="lead", limit=20, offset=40, user=user(is_superuser=True))
    client.list_agents_for_superadmin.assert_awaited_once_with(search="lead", limit=20, offset=40)
    assert result.total == 1 and result.agents[0].partner_label == "Lokesh Tarini"

async def test_fetching_another_organizations_agent_is_flagged_so_the_editor_can_hide_its_items():
    from datetime import UTC, datetime

    from api.routes import workflow as workflow_routes

    published = SimpleNamespace(
        workflow_json={"nodes": [], "edges": []},
        workflow_configurations={},
        template_context_variables={},
        version_number=1,
        status="published",
    )
    agent = SimpleNamespace(
        id=8,
        name="Hospital Booking",
        status="active",
        created_at=datetime.now(UTC),
        current_definition_id=1,
        call_disposition_codes={},
        workflow_uuid="uuid-8",
        released_definition=published,
    )
    client = MagicMock()
    client.get_workflow = AsyncMock(return_value=agent)
    client.get_draft_version = AsyncMock(return_value=None)

    admin = user(role="superadmin", is_superuser=True, selected_organization_id=1)
    with patch.object(workflow_routes, "db_client", client):
        other_org = await workflow_routes.get_workflow(8, user=ActingInOrganization(admin, 3))
        own_org = await workflow_routes.get_workflow(8, user=admin)

    assert other_org["viewing_other_organization"] is True
    assert own_org["viewing_other_organization"] is False
    # The lookup was scoped to the agent's own organization, not the admin's.
    assert client.get_workflow.await_args_list[0].kwargs["organization_id"] == 3
    assert client.get_workflow.await_args_list[1].kwargs["organization_id"] == 1
