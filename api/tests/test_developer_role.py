"""Platform developer role: rule logic (real DB), route guards, maintenance mode."""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from api.db.developer_client import PlatformRoleConflict
from api.db.models import AdminAuditLogModel
from api.routes import developer as developer_routes
from api.routes import superuser
from api.routes.superuser import AdminSetPasswordRequest, ImpersonateRequest
from api.services import maintenance
from api.services.maintenance import API_PREFIX
from api.services.auth import depends as auth_depends

REASON = "unit test"


# --------------------------------------------------------------------------
# Real-database helpers
# --------------------------------------------------------------------------
async def make_user(db, session, *, superuser=False, developer=False, active=True, role=None):
    user, _ = await db.get_or_create_user_by_provider_id(f"dev-role-{uuid.uuid4().hex}")
    user.is_superuser = superuser or developer
    user.is_developer = developer
    user.is_active = active
    if role:
        user.role = role
    await session.flush()
    return user


async def audit_rows(session, **filters):
    stmt = select(AdminAuditLogModel).order_by(AdminAuditLogModel.id)
    for col, val in filters.items():
        stmt = stmt.where(getattr(AdminAuditLogModel, col) == val)
    return list((await session.execute(stmt)).scalars().all())


async def change(db, target, actor, change_, value, **kw):
    return await db.change_platform_role(
        target.id,
        change=change_,
        value=value,
        actor_user_id=None if actor is None else actor.id,
        reason=REASON,
        **kw,
    )


async def assert_refused(db, target, actor, change_, value, code):
    with pytest.raises(PlatformRoleConflict) as exc:
        await change(db, target, actor, change_, value)
    assert exc.value.code == code


# --------------------------------------------------------------------------
# change_platform_role rules
# --------------------------------------------------------------------------
async def test_non_developer_actor_is_rejected_by_the_db_layer(db_session, async_session):
    superadmin = await make_user(db_session, async_session, superuser=True)
    normal = await make_user(db_session, async_session)

    await assert_refused(db_session, normal, superadmin, "superuser", True, "not_developer")
    # A super admin cannot make themselves a developer either.
    await assert_refused(db_session, superadmin, superadmin, "developer", True, "not_developer")
    assert not superadmin.is_developer and not normal.is_superuser
    assert await audit_rows(async_session, target_id=normal.id) == []


async def test_developer_grants_and_revokes_super_admin(db_session, async_session):
    dev = await make_user(db_session, async_session, developer=True)
    target = await make_user(db_session, async_session)

    granted = await change(db_session, target, dev, "superuser", True)
    assert granted.is_superuser and not granted.is_developer
    revoked = await change(db_session, target, dev, "superuser", False)
    assert not revoked.is_superuser


async def test_revoke_resets_legacy_superadmin_role(db_session, async_session):
    dev = await make_user(db_session, async_session, developer=True)
    target = await make_user(db_session, async_session, superuser=True, role="superadmin")

    revoked = await change(db_session, target, dev, "superuser", False)

    assert revoked.is_superuser is False
    assert revoked.role == "normal_user"


async def test_super_admin_flag_rules_for_already_granted_and_developer_targets(
    db_session, async_session
):
    dev = await make_user(db_session, async_session, developer=True)
    other_dev = await make_user(db_session, async_session, developer=True)
    superadmin = await make_user(db_session, async_session, superuser=True)
    normal = await make_user(db_session, async_session)

    await assert_refused(db_session, other_dev, dev, "superuser", False, "user_is_developer")
    await assert_refused(db_session, superadmin, dev, "superuser", True, "already_superuser")
    await assert_refused(db_session, normal, dev, "superuser", False, "not_superuser")
    assert other_dev.is_superuser


async def test_granting_developer_also_sets_superuser(db_session, async_session):
    dev = await make_user(db_session, async_session, developer=True)
    target = await make_user(db_session, async_session)

    updated = await change(db_session, target, dev, "developer", True)

    assert updated.is_developer is True and updated.is_superuser is True


async def test_disabled_account_cannot_become_developer(db_session, async_session):
    dev = await make_user(db_session, async_session, developer=True)
    disabled = await make_user(db_session, async_session, superuser=True, active=False)

    await assert_refused(db_session, disabled, dev, "developer", True, "user_disabled")


async def test_check_constraint_rejects_developer_without_superuser(db_session, async_session):
    user = await make_user(db_session, async_session)

    with pytest.raises(IntegrityError) as exc:
        async with async_session.begin_nested():
            await async_session.execute(
                text("UPDATE users SET is_developer = true, is_superuser = false WHERE id = :i"),
                {"i": user.id},
            )
    assert "ck_users_developer_is_superuser" in str(exc.value)


async def test_the_only_developer_cannot_be_removed(db_session, async_session):
    # Other tests roll back, so this developer is the only one in the database.
    sole = await make_user(db_session, async_session, developer=True)

    await assert_refused(db_session, sole, sole, "developer", False, "last_developer")
    assert sole.is_developer


async def test_one_of_two_developers_can_be_revoked(db_session, async_session):
    first = await make_user(db_session, async_session, developer=True)
    second = await make_user(db_session, async_session, developer=True)

    updated = await change(db_session, second, first, "developer", False)

    assert updated.is_developer is False
    # Still a super admin; only the developer role went away.
    assert updated.is_superuser is True
    # ...and now `first` is the last one again.
    await assert_refused(db_session, first, first, "developer", False, "last_developer")


async def test_developer_disables_and_enables_a_super_admin(db_session, async_session):
    dev = await make_user(db_session, async_session, developer=True)
    superadmin = await make_user(db_session, async_session, superuser=True)

    assert (await change(db_session, superadmin, dev, "active", False)).is_active is False
    assert (await change(db_session, superadmin, dev, "active", True)).is_active is True


async def test_active_change_rules(db_session, async_session):
    dev = await make_user(db_session, async_session, developer=True)
    superadmin = await make_user(db_session, async_session, superuser=True)
    normal = await make_user(db_session, async_session)

    await assert_refused(db_session, dev, dev, "active", False, "user_is_developer")
    await assert_refused(db_session, normal, dev, "active", False, "not_superuser")
    await assert_refused(db_session, superadmin, dev, "active", True, "no_change")
    assert dev.is_active is not False


async def test_unknown_target_is_reported(db_session, async_session):
    dev = await make_user(db_session, async_session, developer=True)

    with pytest.raises(PlatformRoleConflict) as exc:
        await db_session.change_platform_role(
            2_000_000_000, change="superuser", value=True,
            actor_user_id=dev.id, reason=REASON,
        )
    assert exc.value.code == "user_not_found"


# --------------------------------------------------------------------------
# Audit rows
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "target_kind, change_, value, action",
    [
        ("normal", "superuser", True, "developer.superuser.grant"),
        ("superadmin", "superuser", False, "developer.superuser.revoke"),
        ("normal", "developer", True, "developer.developer.grant"),
        ("developer", "developer", False, "developer.developer.revoke"),
        ("superadmin", "active", False, "developer.active.disable"),
        ("disabled_superadmin", "active", True, "developer.active.enable"),
    ],
)
async def test_each_successful_change_writes_exactly_one_audit_row(
    db_session, async_session, target_kind, change_, value, action
):
    actor = await make_user(db_session, async_session, developer=True)
    target = await make_user(
        db_session,
        async_session,
        superuser=target_kind in ("superadmin", "disabled_superadmin"),
        developer=target_kind == "developer",
        active=target_kind != "disabled_superadmin",
    )
    before = {
        "is_superuser": target.is_superuser,
        "is_developer": target.is_developer,
        "is_active": target.is_active is not False,
        "role": target.role,
    }

    updated = await change(
        db_session, target, actor, change_, value,
        ip="203.0.113.9", user_agent="pytest", request_id="req-1",
    )

    rows = await audit_rows(async_session, target_id=target.id)
    assert len(rows) == 1
    row = rows[0]
    assert row.actor_user_id == actor.id
    assert row.actor_role == "developer"
    assert row.action == action
    assert row.target_type == "user"
    assert row.reason == REASON
    assert row.before == before
    assert row.after == {
        "is_superuser": updated.is_superuser,
        "is_developer": updated.is_developer,
        "is_active": updated.is_active is not False,
        "role": updated.role,
    }
    assert row.before != row.after
    assert str(row.ip) == "203.0.113.9" and row.user_agent == "pytest"
    assert row.request_id == "req-1"


async def test_refused_change_writes_no_audit_row(db_session, async_session):
    dev = await make_user(db_session, async_session, developer=True)
    normal = await make_user(db_session, async_session)

    await assert_refused(db_session, normal, dev, "superuser", False, "not_superuser")

    assert await audit_rows(async_session, target_id=normal.id) == []


async def test_cli_change_is_audited_as_cli(db_session, async_session):
    target = await make_user(db_session, async_session, superuser=True)

    await change(db_session, target, None, "developer", True)

    (row,) = await audit_rows(async_session, target_id=target.id)
    assert row.actor_role == "cli"
    assert row.actor_user_id == target.id
    assert row.action == "developer.developer.grant"


class _Args:
    command = "set-password"

    def __init__(self, email):
        self.email = email


def _answers(monkeypatch, *answers):
    from api.scripts import developer_role

    it = iter(answers)
    monkeypatch.setattr(developer_role.getpass, "getpass", lambda prompt="": next(it))
    return developer_role


async def _oauth_developer(db, session):
    user = await make_user(db, session, developer=True)
    user.email = f"{uuid.uuid4().hex}@x.com"
    user.password_hash = None
    await session.flush()
    return user


async def test_cli_set_password_sets_hash_audits_and_revokes(
    db_session, async_session, monkeypatch, no_side_effects
):
    import api.services.auth.user_sessions as sessions
    from api.utils.auth import verify_password

    revoke = AsyncMock()
    monkeypatch.setattr(sessions, "revoke_everything", revoke)
    user = await _oauth_developer(db_session, async_session)
    verified_at = user.email_verified_at
    cli = _answers(monkeypatch, "Correct#Horse1", "Correct#Horse1")

    assert await cli._main(_Args(user.email.upper())) == 0

    await async_session.refresh(user)
    assert user.password_hash and verify_password("Correct#Horse1", user.password_hash)
    assert user.email_verified_at == verified_at
    revoke.assert_awaited_once_with(user.id)
    (row,) = await audit_rows(async_session, target_id=user.id)
    assert row.action == "user.password_set_cli"
    assert row.actor_role == "cli" and row.actor_user_id == user.id
    assert row.before is None and row.after == {"reset": True}
    dump = repr((row.before, row.after, row.reason)).lower()
    assert "correct" not in dump and "hash" not in dump and "$2" not in dump


async def test_cli_set_password_mismatch_changes_nothing(
    db_session, async_session, monkeypatch, no_side_effects
):
    user = await _oauth_developer(db_session, async_session)
    cli = _answers(monkeypatch, "Correct#Horse1", "Different#Horse2")

    assert await cli._main(_Args(user.email)) == 1

    await async_session.refresh(user)
    assert user.password_hash is None
    assert await audit_rows(async_session, target_id=user.id) == []


async def test_cli_set_password_rejects_short_password(
    db_session, async_session, monkeypatch, no_side_effects
):
    user = await _oauth_developer(db_session, async_session)
    cli = _answers(monkeypatch, "short", "short")

    assert await cli._main(_Args(user.email)) == 1

    await async_session.refresh(user)
    assert user.password_hash is None
    assert await audit_rows(async_session, target_id=user.id) == []


async def test_cli_set_password_unknown_email_exits_nonzero(
    db_session, monkeypatch, no_side_effects
):
    cli = _answers(monkeypatch)  # prompting would raise StopIteration

    assert await cli._main(_Args(f"{uuid.uuid4().hex}@nowhere.test")) != 0


async def test_set_maintenance_config_is_audited_and_developer_only(db_session, async_session):
    dev = await make_user(db_session, async_session, developer=True)
    superadmin = await make_user(db_session, async_session, superuser=True)
    key = f"test.maintenance.{uuid.uuid4().hex}"

    with pytest.raises(PlatformRoleConflict) as exc:
        await db_session.set_maintenance_config(key, {"enabled": True}, actor_user_id=superadmin.id)
    assert exc.value.code == "not_developer"
    assert await audit_rows(async_session, actor_user_id=superadmin.id) == []

    await db_session.set_maintenance_config(
        key, {"enabled": True}, actor_user_id=dev.id, reason=REASON
    )

    (row,) = await audit_rows(async_session, actor_user_id=dev.id)
    assert row.action == "developer.maintenance.update"
    assert row.actor_role == "developer"
    assert row.target_type == "platform"
    assert row.before is None and row.after == {"enabled": True}
    assert await db_session.get_maintenance_config(key) == {"enabled": True}


# --------------------------------------------------------------------------
# Route layer (database mocked)
# --------------------------------------------------------------------------
DEV_ACTOR = SimpleNamespace(id=1, is_superuser=True, is_developer=True)
SUPER_ACTOR = SimpleNamespace(id=2, is_superuser=True, is_developer=False)


def make_app():
    app = FastAPI()
    app.include_router(developer_routes.router)
    return app


def route_user(**kw):
    base = dict(
        id=9, email="t@example.com", full_name="T", role="normal_user",
        is_superuser=True, is_developer=False, is_active=True,
        created_at=datetime.now(UTC),
    )
    base.update(kw)
    return SimpleNamespace(**base)


@pytest.fixture
def as_actor(monkeypatch):
    """Authenticate every request as the given user (bearer sessions only)."""

    def _use(user):
        async def fake_authenticate(authorization, x_api_key):
            return user

        monkeypatch.setattr(auth_depends, "_authenticate", fake_authenticate)
        return TestClient(make_app())

    return _use


DEVELOPER_CALLS = [
    ("post", "/developer/users/9/superuser", {"grant": True, "reason": "x"}),
    ("post", "/developer/users/9/superuser", {"grant": False, "reason": "x"}),
    ("post", "/developer/users/9/developer", {"grant": True, "reason": "x"}),
    ("put", "/developer/users/9/status", {"is_active": False, "reason": "x"}),
    ("put", "/developer/maintenance", {"enabled": True}),
    ("get", "/developer/audit-logs", None),
    ("get", "/developer/logs", None),
]


@pytest.mark.parametrize("method, path, body", DEVELOPER_CALLS)
def test_super_admin_gets_403_on_developer_endpoints(as_actor, monkeypatch, method, path, body):
    db = MagicMock()
    monkeypatch.setattr(developer_routes, "db_client", db)
    client = as_actor(SUPER_ACTOR)

    r = client.request(method, path, json=body)

    assert r.status_code == 403
    db.change_platform_role.assert_not_called()


def test_api_key_alone_is_refused_by_get_developer(monkeypatch):
    # Even an API key that resolves to a developer must not open the console:
    # get_developer never forwards x-api-key to the authenticator.
    seen = {}

    async def fake_authenticate(authorization, x_api_key):
        seen["args"] = (authorization, x_api_key)
        if authorization is None:
            raise HTTPException(status_code=401, detail="Unauthorized")
        return DEV_ACTOR

    monkeypatch.setattr(auth_depends, "_authenticate", fake_authenticate)

    r = TestClient(make_app()).get("/developer/users", headers={"X-API-Key": "dev-key"})

    assert r.status_code == 401
    assert seen["args"] == (None, None)


def _role_route_client(as_actor, monkeypatch, *, updated):
    db = SimpleNamespace(change_platform_role=AsyncMock(return_value=updated))
    monkeypatch.setattr(developer_routes, "db_client", db)
    revoke = AsyncMock()
    monkeypatch.setattr(developer_routes, "revoke_everything", revoke)
    return as_actor(DEV_ACTOR), db, revoke


@pytest.mark.parametrize(
    "method, path, body, expect_revoke",
    [
        ("post", "/developer/users/9/superuser", {"grant": False, "reason": "x"}, True),
        ("post", "/developer/users/9/developer", {"grant": False, "reason": "x"}, True),
        ("put", "/developer/users/9/status", {"is_active": False, "reason": "x"}, True),
        ("post", "/developer/users/9/superuser", {"grant": True, "reason": "x"}, False),
        ("post", "/developer/users/9/developer", {"grant": True, "reason": "x"}, False),
        ("put", "/developer/users/9/status", {"is_active": True, "reason": "x"}, False),
    ],
)
def test_sessions_are_revoked_on_revoke_and_disable_only(
    as_actor, monkeypatch, method, path, body, expect_revoke
):
    client, db, revoke = _role_route_client(as_actor, monkeypatch, updated=route_user())

    r = client.request(method, path, json=body)

    assert r.status_code == 200
    db.change_platform_role.assert_awaited_once()
    assert db.change_platform_role.await_args.kwargs["actor_user_id"] == DEV_ACTOR.id
    if expect_revoke:
        revoke.assert_awaited_once_with(9)
    else:
        revoke.assert_not_awaited()


def test_conflict_maps_to_http_status_and_does_not_revoke(as_actor, monkeypatch):
    client, db, revoke = _role_route_client(as_actor, monkeypatch, updated=None)
    db.change_platform_role.side_effect = PlatformRoleConflict("last_developer", "no")

    r = client.post("/developer/users/9/developer", json={"grant": False, "reason": "x"})

    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "last_developer"
    revoke.assert_not_awaited()


def test_blank_reason_is_rejected(as_actor, monkeypatch):
    client, db, _ = _role_route_client(as_actor, monkeypatch, updated=route_user())

    r = client.post("/developer/users/9/superuser", json={"grant": True, "reason": "   "})

    assert r.status_code == 422
    db.change_platform_role.assert_not_awaited()


# --------------------------------------------------------------------------
# Guards in superuser routes
# --------------------------------------------------------------------------
async def test_admin_cannot_set_a_developers_password(monkeypatch):
    db = MagicMock()
    db.get_user_by_id = AsyncMock(
        return_value=SimpleNamespace(id=7, email="d@x.com", is_developer=True)
    )
    db.set_user_password = AsyncMock()
    monkeypatch.setattr(superuser, "db_client", db)

    with pytest.raises(HTTPException) as exc:
        await superuser.admin_set_user_password(
            7, AdminSetPasswordRequest(password="NewPass#2026"), SimpleNamespace(id=1)
        )

    assert exc.value.status_code == 403
    db.set_user_password.assert_not_awaited()


def _sr_db(monkeypatch, *, target_super):
    target = SimpleNamespace(
        id=7, email="t@x.com", is_developer=False, is_superuser=target_super,
        role="normal_user", first_name="A", last_name="B", full_name="A B", name="A B",
        provider_id="p", is_active=True, selected_organization_id=None,
        created_at=datetime(2026, 1, 1),
    )
    db = MagicMock()
    db.get_user_by_id = AsyncMock(return_value=target)
    db.get_user_by_email = AsyncMock(return_value=None)
    db.set_user_password = AsyncMock()
    db.update_user_profile = AsyncMock(return_value=target)
    db.get_organization_by_id = AsyncMock(return_value=None)
    monkeypatch.setattr(superuser, "db_client", db)
    import api.services.auth.user_sessions as sessions
    import api.services.email as email_svc

    monkeypatch.setattr(sessions, "revoke_everything", AsyncMock())
    monkeypatch.setattr(email_svc, "send_admin_password_change_email", AsyncMock(return_value=True))
    return db


@pytest.mark.parametrize("target_id", [7, 2])  # another super admin, and themselves
async def test_super_admin_cannot_reset_super_admin_password(monkeypatch, target_id):
    db = _sr_db(monkeypatch, target_super=True)
    db.get_user_by_id.return_value.id = target_id
    with pytest.raises(HTTPException) as exc:
        await superuser.admin_set_user_password(
            target_id, AdminSetPasswordRequest(password="NewPass#2026"), SUPER_ACTOR
        )
    assert exc.value.status_code == 403
    db.set_user_password.assert_not_awaited()


@pytest.mark.parametrize("target_id", [7, 2])
async def test_super_admin_cannot_change_super_admin_email(monkeypatch, target_id):
    db = _sr_db(monkeypatch, target_super=True)
    db.get_user_by_id.return_value.id = target_id
    with pytest.raises(HTTPException) as exc:
        await superuser.update_user(
            target_id, superuser.UpdateUserRequest(email="new@x.com"), SUPER_ACTOR
        )
    assert exc.value.status_code == 403
    db.update_user_profile.assert_not_awaited()


async def test_super_admin_cannot_change_super_admin_email_via_partner(monkeypatch):
    db = _sr_db(monkeypatch, target_super=True)
    db.get_organization_by_id = AsyncMock(
        return_value=SimpleNamespace(id=5, created_by_user_id=7)
    )
    db.update_user_fields = AsyncMock()
    with pytest.raises(HTTPException) as exc:
        await superuser.update_partner(
            5, superuser.UpdatePartnerRequest(admin_email="new@x.com"), SUPER_ACTOR
        )
    assert exc.value.status_code == 403
    db.update_user_fields.assert_not_awaited()


async def test_developer_can_reset_super_admin_password_and_change_email(monkeypatch):
    db = _sr_db(monkeypatch, target_super=True)
    result = await superuser.admin_set_user_password(
        7, AdminSetPasswordRequest(password="NewPass#2026"), DEV_ACTOR
    )
    assert result.success
    db.set_user_password.assert_awaited_once()

    await superuser.update_user(7, superuser.UpdateUserRequest(email="new@x.com"), DEV_ACTOR)
    assert db.update_user_profile.await_args.kwargs["email"] == "new@x.com"


async def test_super_admin_can_still_manage_normal_users(monkeypatch):
    db = _sr_db(monkeypatch, target_super=False)
    result = await superuser.admin_set_user_password(
        7, AdminSetPasswordRequest(password="NewPass#2026"), SUPER_ACTOR
    )
    assert result.success
    db.set_user_password.assert_awaited_once()

    await superuser.update_user(7, superuser.UpdateUserRequest(email="new@x.com"), SUPER_ACTOR)
    assert db.update_user_profile.await_args.kwargs["email"] == "new@x.com"


# ---- audit rows (real DB) ----
HTTP_REQ = SimpleNamespace(
    client=SimpleNamespace(host="203.0.113.9"),
    headers={"user-agent": "pytest", "x-request-id": "req-1"},
)


@pytest.fixture
def no_side_effects(monkeypatch):
    import api.services.auth.user_sessions as sessions
    import api.services.email as email_svc

    monkeypatch.setattr(sessions, "revoke_everything", AsyncMock())
    monkeypatch.setattr(email_svc, "send_admin_password_change_email", AsyncMock(return_value=True))


async def _audit_for(session, target, action):
    return await audit_rows(session, target_id=target.id, action=action)


async def test_developer_password_reset_of_super_admin_writes_one_row_without_secrets(
    db_session, async_session, no_side_effects
):
    dev = await make_user(db_session, async_session, developer=True)
    target = await make_user(db_session, async_session, superuser=True)
    target.email = f"{uuid.uuid4().hex}@x.com"
    await async_session.flush()

    await superuser.admin_set_user_password(
        target.id, AdminSetPasswordRequest(password="NewPass#2026"), dev, HTTP_REQ
    )

    (row,) = await _audit_for(async_session, target, "user.password_reset")
    assert row.actor_user_id == dev.id and row.actor_role == "developer"
    assert row.target_type == "user" and str(row.ip) == "203.0.113.9"
    assert row.before is None and row.after == {"reset": True}
    dump = repr((row.before, row.after, row.reason)).lower()
    assert "newpass" not in dump and "hash" not in dump and "$2" not in dump


async def test_email_change_writes_one_row_with_before_and_after(
    db_session, async_session, no_side_effects
):
    admin = await make_user(db_session, async_session, superuser=True)
    target = await make_user(db_session, async_session)
    old = f"{uuid.uuid4().hex}@x.com"
    target.email = old
    await async_session.flush()
    new = f"{uuid.uuid4().hex}@X.com"

    await superuser.update_user(target.id, superuser.UpdateUserRequest(email=new), admin, HTTP_REQ)
    # A name-only edit is not an email change.
    await superuser.update_user(
        target.id, superuser.UpdateUserRequest(first_name="Zed"), admin, HTTP_REQ
    )

    (row,) = await _audit_for(async_session, target, "user.email_changed")
    assert row.actor_user_id == admin.id and row.actor_role == "super_admin"
    assert row.before == {"email": old} and row.after == {"email": new.lower()}


async def test_partner_admin_email_change_is_audited(db_session, async_session, no_side_effects):
    admin = await make_user(db_session, async_session, superuser=True)
    target = await make_user(db_session, async_session)
    old = f"{uuid.uuid4().hex}@x.com"
    target.email = old
    await async_session.flush()
    org = await db_session.get_or_create_organization_by_provider_id(
        f"org-{uuid.uuid4().hex}", user_id=target.id
    )
    new = f"{uuid.uuid4().hex}@x.com"
    org_row = org[0] if isinstance(org, tuple) else org
    await async_session.execute(
        text("UPDATE organizations SET created_by_user_id=:u WHERE id=:o"),
        {"u": target.id, "o": org_row.id},
    )

    await superuser.update_partner(
        org_row.id, superuser.UpdatePartnerRequest(admin_email=new), admin, HTTP_REQ
    )

    (row,) = await _audit_for(async_session, target, "user.email_changed")
    assert row.before == {"email": old} and row.after == {"email": new}


async def test_refused_attempts_write_no_audit_row(db_session, async_session, no_side_effects):
    plain_admin = await make_user(db_session, async_session, superuser=True)
    target = await make_user(db_session, async_session, superuser=True)
    target.email = f"{uuid.uuid4().hex}@x.com"
    await async_session.flush()

    with pytest.raises(HTTPException) as e1:
        await superuser.admin_set_user_password(
            target.id, AdminSetPasswordRequest(password="NewPass#2026"), plain_admin, HTTP_REQ
        )
    with pytest.raises(HTTPException) as e2:
        await superuser.update_user(
            target.id, superuser.UpdateUserRequest(email="n@x.com"), plain_admin, HTTP_REQ
        )
    assert e1.value.status_code == e2.value.status_code == 403
    assert await audit_rows(async_session, target_id=target.id) == []


async def test_a_developer_cannot_be_impersonated(monkeypatch):
    db = MagicMock()
    db.get_user_by_provider_id = AsyncMock(
        return_value=SimpleNamespace(id=7, is_developer=True)
    )
    monkeypatch.setattr(superuser, "db_client", db)
    stack_impersonate = AsyncMock()
    monkeypatch.setattr(superuser.stackauth, "impersonate", stack_impersonate)

    with pytest.raises(HTTPException) as exc:
        await superuser.impersonate(
            ImpersonateRequest(provider_user_id="dev-provider"), SimpleNamespace(id=1)
        )

    assert exc.value.status_code == 403
    stack_impersonate.assert_not_awaited()


# --------------------------------------------------------------------------
# maintenance.blocked()
# --------------------------------------------------------------------------
def state(enabled=False, message=None, **disabled_features):
    s = maintenance.normalize({"enabled": enabled, "message": message})
    for key, msg in disabled_features.items():
        s["features"][key] = {"disabled": True, "message": msg}
    return s


def api(path):
    return f"{API_PREFIX}{path}"


def test_global_maintenance_blocks_api_paths():
    body = maintenance.blocked(api("/workflow/1/runs"), state(enabled=True, message="back soon"))
    assert body == {"detail": "back soon", "code": "maintenance", "feature": None}
    assert maintenance.blocked(api("/workflow"), state(enabled=True))["code"] == "maintenance"


@pytest.mark.parametrize(
    "rel",
    ["/health", "/platform/status", "/auth/login", "/developer/maintenance", "/billing/webhooks/stripe"],
)
def test_exempt_prefixes_pass_during_maintenance(rel):
    assert maintenance.blocked(api(rel), state(enabled=True)) is None


@pytest.mark.parametrize("path", ["/", "/docs", "/openapi.json", "/apiv1/workflow", "/api/v10/workflow"])
def test_non_api_paths_pass(path):
    assert maintenance.blocked(path, state(enabled=True)) is None


def test_feature_off_blocks_only_its_prefix():
    s = state(campaigns="paused")
    body = maintenance.blocked(api("/campaign/5/start"), s)
    assert body == {"detail": "paused", "code": "feature_disabled", "feature": "campaigns"}
    assert maintenance.blocked(api("/campaign"), s)["feature"] == "campaigns"
    assert maintenance.blocked(api("/workflow/1"), s) is None
    assert maintenance.blocked(api("/telephony/x"), s) is None


def test_feature_prefix_matches_whole_segments_only():
    s = state(campaigns=None)
    assert maintenance.blocked(api("/campaigns-x"), s) is None
    assert maintenance.blocked(api("/campaign-x/1"), s) is None
    assert maintenance.blocked(api("/campaign"), s) is not None


def test_billing_webhooks_stay_open_when_billing_is_off():
    s = state(billing=None)
    assert maintenance.blocked(api("/billing/checkout"), s)["feature"] == "billing"
    assert maintenance.blocked(api("/billing/webhooks/stripe"), s) is None


def test_default_messages_and_public_status():
    assert maintenance.blocked(api("/x"), state(enabled=True))["detail"] == maintenance.DEFAULT_MESSAGE
    feat = maintenance.blocked(api("/campaign"), state(campaigns=None))
    assert feat["detail"] == maintenance.DEFAULT_FEATURE_MESSAGE
    status = maintenance.public_status(state(enabled=True, campaigns=None))
    assert status["maintenance"] is True
    assert [f["key"] for f in status["disabled_features"]] == ["campaigns"]


# --------------------------------------------------------------------------
# MaintenanceMiddleware end to end
# --------------------------------------------------------------------------
@pytest.fixture
def maintenance_client(monkeypatch):
    app = FastAPI()
    app.add_middleware(maintenance.MaintenanceMiddleware)

    @app.get(api("/workflow/ping"))
    async def ping():
        return {"ok": True}

    @app.get(api("/campaign/list"))
    async def campaigns():
        return {"ok": True}

    @app.post(api("/auth/login"))
    async def login():
        return {"ok": True}

    @app.get(api("/platform/status"))
    async def status():
        return {"ok": True}

    current = {"state": state(enabled=True)}

    async def fake_get_state():
        return current["state"]

    monkeypatch.setattr(maintenance, "get_state", fake_get_state)
    client = TestClient(app)
    client.current = current
    return client


def _developer_is(monkeypatch, value):
    async def fake(scope):
        return value

    monkeypatch.setattr(maintenance, "_is_developer", fake)


def test_non_developer_gets_503_with_retry_after(maintenance_client, monkeypatch):
    _developer_is(monkeypatch, False)

    r = maintenance_client.get(api("/workflow/ping"))

    assert r.status_code == 503
    assert r.json()["code"] == "maintenance"
    assert r.headers["retry-after"] == str(maintenance.RETRY_AFTER_SECONDS)


def test_feature_switch_blocks_only_that_feature(maintenance_client, monkeypatch):
    _developer_is(monkeypatch, False)
    maintenance_client.current["state"] = state(campaigns="paused")

    r = maintenance_client.get(api("/campaign/list"))

    assert r.status_code == 503
    assert r.json() == {"detail": "paused", "code": "feature_disabled", "feature": "campaigns"}
    assert maintenance_client.get(api("/workflow/ping")).status_code == 200


def test_developer_bearer_gets_through(maintenance_client, monkeypatch):
    async def fake_authenticate(authorization, x_api_key):
        assert authorization == "Bearer dev-token"
        return SimpleNamespace(is_developer=True)

    monkeypatch.setattr(auth_depends, "_authenticate", fake_authenticate)

    r = maintenance_client.get(api("/workflow/ping"), headers={"Authorization": "Bearer dev-token"})

    assert r.status_code == 200


def test_super_admin_bearer_does_not_get_through(maintenance_client, monkeypatch):
    async def fake_authenticate(authorization, x_api_key):
        return SimpleNamespace(is_developer=False, is_superuser=True)

    monkeypatch.setattr(auth_depends, "_authenticate", fake_authenticate)

    r = maintenance_client.get(api("/workflow/ping"), headers={"Authorization": "Bearer t"})

    assert r.status_code == 503


def test_invalid_bearer_does_not_get_through(maintenance_client, monkeypatch):
    async def fake_authenticate(authorization, x_api_key):
        raise HTTPException(status_code=401, detail="Unauthorized")

    monkeypatch.setattr(auth_depends, "_authenticate", fake_authenticate)

    r = maintenance_client.get(api("/workflow/ping"), headers={"Authorization": "Bearer bad"})

    assert r.status_code == 503


def test_api_key_alone_does_not_bypass(maintenance_client, monkeypatch):
    authenticate = AsyncMock(return_value=SimpleNamespace(is_developer=True))
    monkeypatch.setattr(auth_depends, "_authenticate", authenticate)

    r = maintenance_client.get(api("/workflow/ping"), headers={"X-API-Key": "dev-key"})

    assert r.status_code == 503
    authenticate.assert_not_awaited()


@pytest.mark.parametrize("method, path", [("post", "/auth/login"), ("get", "/platform/status")])
def test_login_and_status_stay_reachable_during_maintenance(
    maintenance_client, monkeypatch, method, path
):
    _developer_is(monkeypatch, False)

    assert maintenance_client.request(method, api(path)).status_code == 200


def test_everything_passes_when_maintenance_is_off(maintenance_client, monkeypatch):
    _developer_is(monkeypatch, False)
    maintenance_client.current["state"] = state()

    assert maintenance_client.get(api("/workflow/ping")).status_code == 200
