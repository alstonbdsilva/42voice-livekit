"""Editing a campaign's agent, telephony configuration and contact file."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from api.routes import campaign as campaign_routes
from api.routes.campaign import UpdateCampaignRequest, _setup_changes


def _campaign(**over):
    base = dict(
        state="created",
        workflow_id=1,
        telephony_configuration_id=10,
        source_type="csv",
        source_id="campaigns/5/old.csv",
        orchestrator_metadata={},
    )
    base.update(over)
    return SimpleNamespace(**base)


@pytest.fixture
def deps():
    with (
        patch.object(campaign_routes, "db_client") as dbc,
        patch.object(campaign_routes, "_validate_campaign_source", AsyncMock()) as check,
        patch.object(
            campaign_routes,
            "resolve_outbound_configuration_id",
            AsyncMock(side_effect=lambda requested, org, db: requested),
        ),
    ):
        dbc.get_workflow = AsyncMock(return_value=SimpleNamespace(id=2))
        yield SimpleNamespace(db=dbc, check=check)


async def test_unchanged_values_need_no_checks_even_while_running(deps):
    request = UpdateCampaignRequest(
        workflow_id=1, telephony_configuration_id=10, source_id="campaigns/5/old.csv"
    )
    assert await _setup_changes(_campaign(state="running"), request, 5) == {}
    deps.check.assert_not_awaited()


async def test_a_new_campaign_can_swap_all_three_and_they_are_validated(deps):
    request = UpdateCampaignRequest(
        workflow_id=2, telephony_configuration_id=11, source_id="campaigns/5/new.csv"
    )
    changes = await _setup_changes(_campaign(), request, 5)

    assert changes == {
        "workflow_id": 2,
        "telephony_configuration_id": 11,
        "source_id": "campaigns/5/new.csv",
    }
    deps.db.get_workflow.assert_awaited_once_with(2, organization_id=5)
    assert deps.check.call_args.kwargs["source_id"] == "campaigns/5/new.csv"
    assert deps.check.call_args.kwargs["telephony_configuration_id"] == 11


@pytest.mark.parametrize("state", ["syncing", "running", "paused"])
async def test_a_started_campaign_keeps_its_setup(deps, state):
    with pytest.raises(HTTPException) as error:
        await _setup_changes(_campaign(state=state), UpdateCampaignRequest(workflow_id=2), 5)
    assert error.value.status_code == 400
    deps.check.assert_not_awaited()


async def test_an_agent_of_another_organization_is_not_found(deps):
    deps.db.get_workflow = AsyncMock(return_value=None)
    with pytest.raises(HTTPException) as error:
        await _setup_changes(_campaign(), UpdateCampaignRequest(workflow_id=99), 5)
    assert error.value.status_code == 404


async def test_a_redial_keeps_its_contacts_but_may_change_the_agent(deps):
    redial = _campaign(orchestrator_metadata={"parent_campaign_id": 3})
    with pytest.raises(HTTPException):
        await _setup_changes(redial, UpdateCampaignRequest(source_id="campaigns/5/x.csv"), 5)

    assert await _setup_changes(redial, UpdateCampaignRequest(workflow_id=2), 5) == {
        "workflow_id": 2
    }
    deps.check.assert_not_awaited()
