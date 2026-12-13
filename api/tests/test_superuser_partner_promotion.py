from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api.routes.superuser as su
from api.db.organization_client import PartnerStatusConflict
from api.services.auth import depends as auth_depends
from api.services.auth.depends import get_superuser

ACTOR = SimpleNamespace(id=1, role="superadmin", is_superuser=True)


def _user(id=10, role="normal_user"):
    return SimpleNamespace(
        id=id,
        email=f"u{id}@example.com",
        first_name="A",
        last_name="B",
        name="A B",
        full_name="A B",
        provider_id=f"p{id}",
        role=role,
        selected_organization_id=100,
        is_superuser=False,
        is_active=True,
        created_at=datetime.now(UTC),
    )


@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    app.include_router(su.router)
    app.dependency_overrides[get_superuser] = lambda: ACTOR
    db = SimpleNamespace(
        get_user_by_id=AsyncMock(return_value=_user()),
        get_organization_by_id=AsyncMock(
            return_value=SimpleNamespace(id=100, provider_id="org100")
        ),
        set_user_partner_status=AsyncMock(),
    )
    monkeypatch.setattr(su, "db_client", db)
    c = TestClient(app)
    c.db = db
    c.app_ = app
    return c


def test_promote_happy_path(client):
    client.db.set_user_partner_status.return_value = _user(role="partner_admin")

    r = client.post(
        "/superuser/users/10/promote-to-partner",
        json={"reason": "upgrade"},
        headers={"user-agent": "pytest-agent", "x-request-id": "req-1"},
    )

    assert r.status_code == 200
    assert r.json()["role"] == "partner_admin"
    client.db.set_user_partner_status.assert_awaited_once()
    args, kwargs = client.db.set_user_partner_status.await_args
    assert args == (10,)
    assert kwargs["to_partner"] is True
    assert kwargs["actor_user_id"] == 1
    assert kwargs["actor_role"] == "superadmin"
    assert kwargs["reason"] == "upgrade"
    assert kwargs["user_agent"] == "pytest-agent"
    assert kwargs["request_id"] == "req-1"


def test_demote_happy_path(client):
    client.db.set_user_partner_status.return_value = _user(role="normal_user")

    r = client.post("/superuser/users/10/demote-to-client", json={"reason": "churn"})

    assert r.status_code == 200
    assert r.json()["role"] == "normal_user"
    args, kwargs = client.db.set_user_partner_status.await_args
    assert args == (10,)
    assert kwargs["to_partner"] is False
    assert kwargs["reason"] == "churn"


@pytest.mark.parametrize("path", ["promote-to-partner", "demote-to-client"])
def test_missing_user_404(client, path):
    client.db.get_user_by_id.return_value = None
    r = client.post(f"/superuser/users/10/{path}", json={"reason": "x"})
    assert r.status_code == 404
    client.db.set_user_partner_status.assert_not_awaited()


def test_blank_reason_422(client):
    r = client.post("/superuser/users/10/promote-to-partner", json={"reason": "  "})
    assert r.status_code == 422


@pytest.mark.parametrize(
    "path,code",
    [
        ("promote-to-partner", "already_partner"),
        ("promote-to-partner", "user_is_superuser"),
        ("promote-to-partner", "client_not_in_own_org"),  # >1 org or shared org
        ("promote-to-partner", "no_selected_org"),
        ("demote-to-client", "not_partner"),
        ("demote-to-client", "partner_has_clients"),
        ("demote-to-client", "partner_org_mismatch"),
        ("demote-to-client", "no_selected_org"),
    ],
)
def test_conflict_maps_to_409(client, path, code):
    client.db.set_user_partner_status.side_effect = PartnerStatusConflict(
        code, "nope"
    )

    r = client.post(f"/superuser/users/10/{path}", json={"reason": "x"})

    assert r.status_code == 409
    assert r.json() == {"detail": {"code": code, "message": "nope"}}


@pytest.mark.parametrize("path", ["promote-to-partner", "demote-to-client"])
def test_partner_admin_caller_gets_403(client, monkeypatch, path):
    client.app_.dependency_overrides.clear()
    partner_admin = SimpleNamespace(
        id=5, role="partner_admin", is_superuser=False, selected_organization_id=100
    )
    monkeypatch.setattr(
        auth_depends, "get_user", AsyncMock(return_value=partner_admin)
    )

    r = client.post(f"/superuser/users/10/{path}", json={"reason": "x"})

    assert r.status_code == 403
    client.db.get_user_by_id.assert_not_awaited()
    client.db.set_user_partner_status.assert_not_awaited()
