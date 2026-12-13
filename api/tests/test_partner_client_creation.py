"""Partner slice 3: client creation lands in its own linked org (DB-backed)."""

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import text

import api.routes.superuser as su
from api.db.db_client import DBClient
from api.db.organization_client import PartnerStatusConflict
from api.db.platform_client import PlatformClient
from api.services import accounts
from api.services.billing import trial


@pytest.fixture
async def db(test_engine, monkeypatch):
    db, plat = DBClient(), PlatformClient()
    for mod in (accounts, trial, su):
        monkeypatch.setattr(mod, "db_client", db)
    monkeypatch.setattr(trial, "platform_client", plat)
    monkeypatch.setattr(accounts, "ensure_organization_bootstrapped", AsyncMock())
    await plat.upsert_platform_config(
        trial.TRIAL_KEY,
        {"enabled": True, "days": 14, "minutes": 30, "max_per_ip_per_day": 3,
         "blocked_email_domains": []},
    )
    yield db
    await db.engine.dispose()
    await plat.engine.dispose()


def _email():
    return f"{uuid.uuid4().hex[:12]}@example.com"


async def _partner(db):
    """A partner admin user + partner org (user is created_by and member)."""
    user = await db.create_user_with_email(_email(), None, role="partner_admin")
    org, _ = await db.get_or_create_organization_by_provider_id(
        f"partner_{user.provider_id}", user.id, org_type="partner"
    )
    async with db.async_session() as s:
        await s.execute(
            text("UPDATE organizations SET created_by_user_id=:u WHERE id=:o"),
            {"u": user.id, "o": org.id},
        )
        await s.commit()
    await db.add_user_to_organization(user.id, org.id)
    await db.update_user_selected_organization(user.id, org.id)
    return user, org


async def _client(db, partner_org_id):
    return await accounts.create_partner_client_account(
        partner_org_id=partner_org_id, email=_email(), password_hash="x"
    )


async def test_client_gets_own_linked_org_and_trial(db):
    admin, porg = await _partner(db)
    user, org, res = await _client(db, porg.id)

    assert res["granted"]
    fresh = await db.get_organization_by_id(org.id)
    assert fresh.org_type == "customer" and fresh.partner_org_id == porg.id
    assert fresh.partner_linked_at is not None
    assert fresh.created_by_user_id == user.id  # client is its billing admin
    assert fresh.provider_id == f"org_{user.provider_id}"
    assert user.role == "normal_user"
    assert [u.id for u in await db.get_organization_users(org.id)] == [user.id]
    # the partner org has only its admin; the client is not a member of it
    assert [u.id for u in await db.get_organization_users(porg.id)] == [admin.id]
    acct = await db.get_billing_account(org.id)
    assert acct.status == "trialing"
    u2 = await db.get_user_by_id(user.id)
    assert u2.selected_organization_id == org.id


async def test_trial_cap_per_partner_rolling_30_days(db, monkeypatch):
    monkeypatch.setattr(db, "get_billing_setting", AsyncMock(return_value={"value": 2}))
    _, porg = await _partner(db)
    _, other = await _partner(db)
    a = await _client(db, porg.id)
    b = await _client(db, porg.id)
    c = await _client(db, porg.id)
    assert a[2]["granted"] and b[2]["granted"]
    assert c[2] == {"granted": False, "reason": "partner_cap"}
    acct = await db.get_billing_account(c[1].id)
    assert acct.status == "read_only" and acct.trial_denied_reason == "partner_cap"
    # cap is per partner
    assert (await _client(db, other.id))[2]["granted"]
    # grants older than 30 days stop counting
    async with db.async_session() as s:
        await s.execute(
            text("UPDATE trial_grants SET granted_at=:t WHERE organization_id=:o"),
            {"t": datetime.now(UTC) - timedelta(days=31), "o": a[1].id},
        )
        await s.commit()
    assert (await _client(db, porg.id))[2]["granted"]


async def test_non_partner_org_refused_and_no_user_created(db):
    user, org, _ = await _client(db, (await _partner(db))[1].id)
    email = _email()
    with pytest.raises(accounts.PartnerClientError) as e:
        await accounts.create_partner_client_account(
            partner_org_id=org.id, email=email, password_hash="x"
        )
    assert e.value.code == "partner_not_found"
    assert await db.get_user_by_email(email) is None


async def test_partner_lists_only_own_clients_and_cannot_manage_foreign(db):
    a_admin, a_org = await _partner(db)
    b_admin, b_org = await _partner(db)
    a_client, _, _ = await _client(db, a_org.id)
    b_client, _, _ = await _client(db, b_org.id)

    assert [u.id for u, _ in await db.get_partner_clients(a_org.id)] == [a_client.id]
    assert [u.id for u, _ in await db.get_partner_clients(b_org.id)] == [b_client.id]

    caller = SimpleNamespace(
        id=a_admin.id, is_superuser=False, role="partner_admin",
        selected_organization_id=a_org.id,
    )
    assert (await su._get_manageable_user(a_client.id, caller)).id == a_client.id
    assert (await su._get_manageable_user(a_admin.id, caller)).id == a_admin.id
    with pytest.raises(HTTPException) as e:
        await su._get_manageable_user(b_client.id, caller)
    assert e.value.status_code == 403


async def test_promote_demote_delete_preconditions(db):
    admin, porg = await _partner(db)
    client, corg, _ = await _client(db, porg.id)
    kw = dict(actor_user_id=admin.id, actor_role="superadmin", reason="t")

    with pytest.raises(PartnerStatusConflict) as e:
        await db.set_user_partner_status(client.id, to_partner=True, **kw)
    assert e.value.code == "client_of_partner"

    with pytest.raises(PartnerStatusConflict) as e:
        await db.set_user_partner_status(admin.id, to_partner=False, **kw)
    assert e.value.code == "partner_has_clients"

    sa = SimpleNamespace(id=0, selected_organization_id=None, is_superuser=True)
    with pytest.raises(HTTPException) as e:
        await su.delete_partner(porg.id, user=sa)
    assert e.value.status_code == 409
    assert e.value.detail["code"] == "partner_has_clients"

    # unlinking the client frees the partner and makes the client promotable
    async with db.async_session() as s:
        await s.execute(
            text("UPDATE organizations SET partner_org_id=NULL WHERE id=:o"), {"o": corg.id}
        )
        await s.commit()
    assert (await db.set_user_partner_status(client.id, to_partner=True, **kw)).role == "partner_admin"
    assert (await db.set_user_partner_status(admin.id, to_partner=False, **kw)).role == "normal_user"


async def test_superuser_create_route_logic_uses_linked_org(db, monkeypatch):
    admin, porg = await _partner(db)
    monkeypatch.setattr(
        "api.services.email.send_welcome_credentials_email", AsyncMock()
    )
    req = su.CreateUserRequest(email=_email(), partner_organization_id=999999)
    # partner admin: requested org is ignored, own org used
    resp = await su.create_normal_user_by_superadmin(
        req,
        user=SimpleNamespace(
            id=admin.id, is_superuser=False, role="partner_admin",
            selected_organization_id=porg.id,
        ),
    )
    assert resp.organization_id != porg.id
    org = await db.get_organization_by_id(resp.organization_id)
    assert org.partner_org_id == porg.id and org.org_type == "customer"
