"""Superadmin partner overview endpoint: access rules and response shape.

The database is replaced by mocks; the SQL itself was checked against the dev DB.
"""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from api.enums import UserRole
from api.routes import superuser


def org(id=3, created_by=4):
    return SimpleNamespace(id=id, created_by_user_id=created_by)


def overview(**over):
    base = {
        "stats": {
            "agents_total": 2,
            "agents_active": 1,
            "calls_total": 5,
            "calls_completed": 4,
            "last_activity_at": datetime(2026, 11, 1, tzinfo=UTC),
        },
        "agents": [
            {
                "id": 7,
                "name": "Lead Qualification",
                "status": "active",
                "owner_user_id": 4,
                "owner_email": "owner@x.com",
                "created_at": datetime(2026, 10, 1, tzinfo=UTC),
                "total_runs": 5,
                "completed_runs": 4,
                "last_run_at": None,
            }
        ],
        "recent_runs": [
            {
                "id": 1,
                "name": "WR-1",
                "workflow_id": 7,
                "workflow_name": "Lead Qualification",
                "mode": "smallwebrtc",
                "state": "completed",
                "is_completed": True,
                "created_at": None,
            }
        ],
        "campaigns": [
            {"id": 1, "name": "Outreach", "state": "created", "agent_name": "Lead Qualification"}
        ],
        "phone_numbers": [{"id": 1, "address": "+911234567890", "provider": "twilio"}],
        "per_user": {4: {"agents": 1, "runs": 5}},
    }
    base.update(over)
    return base


def db(org_row, data=None):
    client = MagicMock()
    client.get_organization_by_id = AsyncMock(return_value=org_row)
    client.get_organization_overview = AsyncMock(return_value=data or overview())
    return client


def user(role, id=1, is_superuser=False, selected_org=None):
    return SimpleNamespace(
        id=id, role=role, is_superuser=is_superuser, selected_organization_id=selected_org
    )


async def test_superadmin_gets_the_full_overview():
    client = db(org())
    with patch.object(superuser, "db_client", client):
        result = await superuser.get_partner_overview(
            3, user(UserRole.SUPERADMIN.value, is_superuser=True)
        )
    client.get_organization_overview.assert_awaited_once_with(3)
    assert result.stats.agents_total == 2 and result.stats.calls_completed == 4
    assert result.agents[0].owner_email == "owner@x.com"
    assert result.recent_runs[0].state == "completed"
    assert result.campaigns[0].name == "Outreach"
    assert result.phone_numbers[0].provider == "twilio"
    assert [(u.user_id, u.agents, u.runs) for u in result.client_usage] == [(4, 1, 5)]


async def test_unknown_partner_is_a_404():
    with patch.object(superuser, "db_client", db(None)):
        with pytest.raises(HTTPException) as exc:
            await superuser.get_partner_overview(
                99, user(UserRole.SUPERADMIN.value, is_superuser=True)
            )
    assert exc.value.status_code == 404


async def test_partner_admin_can_see_their_own_organization_only():
    own = user(UserRole.PARTNER_ADMIN.value, id=4, selected_org=3)
    with patch.object(superuser, "db_client", db(org(id=3))):
        assert (await superuser.get_partner_overview(3, own)).stats.agents_total == 2

    other_org_client = db(org(id=8, created_by=77))
    with patch.object(superuser, "db_client", other_org_client):
        with pytest.raises(HTTPException) as exc:
            await superuser.get_partner_overview(8, own)
    assert exc.value.status_code == 403
    # Another partner's data is never even queried.
    other_org_client.get_organization_overview.assert_not_called()
