"""Tenant-isolation fixes: partners never take over a client account; embed by partner works."""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI, HTTPException

import api.routes.partner as partner_mod
import api.routes.partner_commission as pc_mod
import api.routes.superuser as su
import api.services.quota_service as quota
import api.services.workflow.embed_session_service as embed
from api.services.auth.depends import get_user

PARTNER_ORG, CLIENT_ORG = 10, 20


def _caller(role="partner_admin", superuser=False, org=PARTNER_ORG):
    return SimpleNamespace(id=1, role=role, is_superuser=superuser, selected_organization_id=org)


def _target():
    return SimpleNamespace(
        id=2, is_superuser=False, role="normal_user", email="c@x.com", first_name="A",
        last_name="B", full_name="A B", name="A B", provider_id="p", is_active=True,
        selected_organization_id=CLIENT_ORG, created_at=datetime(2026, 1, 1),
    )


@pytest.fixture
def fake_db(monkeypatch):
    db = SimpleNamespace(
        get_user_by_id=AsyncMock(return_value=_target()),
        is_partner_client_user=AsyncMock(return_value=True),
        get_user_by_email=AsyncMock(return_value=None),
        update_user_profile=AsyncMock(return_value=_target()),
        set_user_active=AsyncMock(),
        get_organization_by_id=AsyncMock(return_value=None),
    )
    monkeypatch.setattr(su, "db_client", db)
    return db


async def test_partner_cannot_change_client_email_or_status(fake_db):
    for call in (
        su.update_user(2, su.UpdateUserRequest(email="evil@x.com"), _caller()),
        su.set_user_status(2, su.SetActiveRequest(is_active=False), _caller()),
    ):
        with pytest.raises(HTTPException) as e:
            await call
        assert e.value.status_code == 403
        assert e.value.detail["code"] == "partner_cannot_manage_client_account"
    fake_db.update_user_profile.assert_not_called()
    fake_db.set_user_active.assert_not_called()


async def test_partner_can_edit_name_and_superuser_can_change_email_and_status(fake_db):
    await su.update_user(2, su.UpdateUserRequest(first_name="New"), _caller())
    assert fake_db.update_user_profile.await_args.kwargs["email"] is None
    root = _caller(role="normal_user", superuser=True, org=None)
    await su.update_user(2, su.UpdateUserRequest(email="new@x.com"), root)
    assert fake_db.update_user_profile.await_args.kwargs["email"] == "new@x.com"
    await su.set_user_status(2, su.SetActiveRequest(is_active=False), root)
    fake_db.set_user_active.assert_awaited_once_with(2, False)


async def test_partner_supplied_password_ignored_and_emailed(fake_db, monkeypatch):
    created, sent = {}, AsyncMock()

    async def _create(**kw):
        created.update(kw)
        return _target(), SimpleNamespace(id=CLIENT_ORG, provider_id="o"), None

    import api.services.accounts as accounts
    import api.services.email as email_mod
    import api.utils.auth as auth

    monkeypatch.setattr(accounts, "create_partner_client_account", _create)
    monkeypatch.setattr(email_mod, "send_welcome_credentials_email", sent)
    monkeypatch.setattr(auth, "hash_password", lambda p: f"h:{p}")
    monkeypatch.setattr(auth, "generate_temporary_password", lambda: "TEMPPW")
    req = su.CreateUserRequest(
        email="n@x.com", password="ChosenByPartner1!", partner_organization_id=PARTNER_ORG
    )
    await su.create_normal_user_by_superadmin(req, _caller())
    assert created["password_hash"] == "h:TEMPPW" and created["must_change_password"] is True
    assert sent.await_args.kwargs["temporary_password"] == "TEMPPW"


def _client(user, monkeypatch):
    org = SimpleNamespace(id=PARTNER_ORG, org_type="partner", created_by_user_id=1)
    monkeypatch.setattr(pc_mod, "db_client", SimpleNamespace(get_organization_by_id=AsyncMock(return_value=org)))
    monkeypatch.setattr(partner_mod, "db_client", SimpleNamespace(get_partner_clients=AsyncMock(return_value=[])))
    app = FastAPI()
    app.include_router(partner_mod.router)
    app.dependency_overrides[get_user] = lambda: user
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_partner_users_routes_refuse_legacy_user_and_api_key(monkeypatch):
    async with _client(_caller(role="normal_user"), monkeypatch) as c:
        assert (await c.get("/partner/users")).status_code == 403
        assert (await c.post("/partner/users", json={"email": "a@b.com"})).status_code == 403
    async with _client(_caller(), monkeypatch) as c:
        assert (await c.get("/partner/users")).status_code == 200
        assert (await c.get("/partner/users", headers={"X-API-Key": "k"})).status_code == 403
        r = await c.post("/partner/users", json={"email": "a@b.com"}, headers={"X-API-Key": "k"})
        assert r.status_code == 403


async def test_partner_created_embed_authorizes_on_client_org(monkeypatch):
    token = SimpleNamespace(created_by=1, organization_id=CLIENT_ORG, workflow_id=5)
    client_org = SimpleNamespace(id=CLIENT_ORG, partner_org_id=PARTNER_ORG)
    member = AsyncMock(return_value=False)
    db = SimpleNamespace(
        get_user_by_id=AsyncMock(side_effect=lambda uid: _caller() if uid == 1 else None),
        get_organization_by_id=AsyncMock(return_value=client_org),
        get_workflow=AsyncMock(return_value=SimpleNamespace(id=5, user_id=99)),
        is_user_member_of_organization=member,
    )
    monkeypatch.setattr(embed, "db_client", db)
    monkeypatch.setattr(quota, "db_client", db)

    actor = await embed.load_embed_actor(token)
    assert actor.is_acting and actor.selected_organization_id == CLIENT_ORG and actor.id == 1
    # Passes the membership gate (owner 99 is missing, so it stops right after it).
    r = await embed.authorize_embed_workflow_run_start(embed_token=token, workflow_run_id=1)
    assert r.error_code == "user_not_found"
    member.assert_not_called()

    # A partner admin of a different partner is still refused (not a member).
    db.get_organization_by_id = AsyncMock(return_value=SimpleNamespace(id=20, partner_org_id=777))
    r = await embed.authorize_embed_workflow_run_start(embed_token=token, workflow_run_id=1)
    assert r.error_code == "workflow_not_found"
    # Workflow not in the token's org: org-scoped lookup finds nothing.
    db.get_workflow = AsyncMock(return_value=None)
    db.get_organization_by_id = AsyncMock(return_value=client_org)
    r = await embed.authorize_embed_workflow_run_start(embed_token=token, workflow_run_id=1)
    assert r.error_code == "workflow_not_found"
