"""Phase 2: sign-in code on untrusted browsers, trusted devices, revocable
sessions with rotating refresh tokens. Runs against the real test database
and Redis (only email sending and the rate limiter are faked)."""

import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from api.routes.auth import router
from api.services.auth import depends as auth_depends
from api.services.auth import devices, otp, rate_limits, user_sessions
from api.utils.auth import (
    create_jwt_token,
    create_password_reset_token,
    hash_password,
)

PASSWORD = "correct-horse-1"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


@pytest.fixture
async def env(db_session, monkeypatch):
    sent: list[tuple[str, str]] = []

    async def send_otp_email(email, code):
        sent.append((email, code))
        return True

    monkeypatch.setattr(auth_depends, "AUTH_PROVIDER", "local")
    monkeypatch.setattr(otp, "AUTH_SIGNIN_OTP_REQUIRED", True)
    monkeypatch.setattr(otp, "send_otp_email", send_otp_email)
    monkeypatch.setattr(devices, "AUTH_DEVICE_COOKIE_SECURE", "true")
    monkeypatch.setattr(devices, "ip_country", lambda request: None)
    limiter = rate_limits.rate_limiter
    monkeypatch.setattr(limiter, "acquire_token", AsyncMock(return_value=True))
    monkeypatch.setattr(limiter, "is_rate_limited", AsyncMock(return_value=False))

    app = FastAPI()
    app.include_router(router)

    def browser() -> AsyncClient:
        return AsyncClient(
            transport=ASGITransport(app=app),
            base_url="https://test",
            headers={"user-agent": UA},
        )

    async def make_user(superuser=False):
        user = await db_session.create_user_with_email(
            email=f"u{uuid.uuid4().hex[:10]}@example.com",
            password_hash=hash_password(PASSWORD),
            email_verified_at=datetime.now(UTC),
        )
        if superuser:
            await db_session.update_user_fields(user.id, is_superuser=True)
        return user

    class Env:
        pass

    e = Env()
    e.db, e.sent, e.browser, e.make_user, e.app = db_session, sent, browser, make_user, app
    return e


async def _login(client, email, password=PASSWORD):
    return await client.post("/auth/login", json={"email": email, "password": password})


async def _sign_in(env, client, user, *, trust: bool) -> dict:
    """Password + emailed code. Returns the AuthResponse body."""
    first = await _login(client, user.email)
    assert first.status_code == 200, first.text
    body = first.json()
    if not body.get("otp_required"):
        return body
    code = env.sent[-1][1]
    assert env.sent[-1][0] == user.email
    verified = await client.post(
        "/auth/otp/verify",
        json={"challenge_id": body["challenge_id"], "code": code, "trust_device": trust},
    )
    assert verified.status_code == 200, verified.text
    return verified.json()


def _bearer(token):
    return {"Authorization": f"Bearer {token}"}


async def _me(client, token):
    return await client.get("/auth/me", headers=_bearer(token))


# --- acceptance: new browser asks for a code; trust skips it ---------------


async def test_new_browser_asks_for_code_then_trust_skips_it(env):
    user = await env.make_user()
    async with env.browser() as a:
        first = await _login(a, user.email)
        assert first.status_code == 200
        assert first.json()["otp_required"] is True
        assert "token" not in first.json()

        session = await _sign_in(env, a, user, trust=True)
        assert session["refresh_token"] and session["expires_in"] == 900
        assert (await _me(a, session["token"])).status_code == 200
        assert a.cookies.get("__Host-42v_dev")

        sent_before = len(env.sent)
        again = await _login(a, user.email)
        assert again.status_code == 200
        assert again.json()["token"]
        assert len(env.sent) == sent_before  # no code this time

    async with env.browser() as b:  # another browser still needs a code
        assert (await _login(b, user.email)).json()["otp_required"] is True


async def test_not_ticking_trust_asks_again_next_time(env):
    user = await env.make_user()
    async with env.browser() as a:
        await _sign_in(env, a, user, trust=False)
        assert (await _login(a, user.email)).json()["otp_required"] is True


async def test_wrong_password_never_sends_a_code(env):
    user = await env.make_user()
    async with env.browser() as a:
        res = await _login(a, user.email, "wrong-password")
        assert res.status_code == 401
        assert env.sent == []


async def test_superuser_gets_a_login_code_and_can_use_it(env):
    user = await env.make_user(superuser=True)
    async with env.browser() as a:
        session = await _sign_in(env, a, user, trust=False)
        assert session["user"]["is_superuser"] is True
        assert (await _me(a, session["token"])).status_code == 200


async def test_country_change_revokes_trust(env, monkeypatch):
    user = await env.make_user()
    monkeypatch.setattr(devices, "ip_country", lambda request: "IN")
    async with env.browser() as a:
        await _sign_in(env, a, user, trust=True)
        assert (await _login(a, user.email)).json().get("token")
        monkeypatch.setattr(devices, "ip_country", lambda request: "US")
        assert (await _login(a, user.email)).json()["otp_required"] is True
        monkeypatch.setattr(devices, "ip_country", lambda request: "IN")
        assert (await _login(a, user.email)).json()["otp_required"] is True


async def test_trust_slides_but_is_capped_at_90_days(monkeypatch):
    from types import SimpleNamespace

    now = datetime.now(UTC)
    touched = {}

    async def touch(device_id, *, ip, country, expires_at):
        touched["expires_at"] = expires_at

    def granted(days_ago):
        return SimpleNamespace(
            id=uuid.uuid4(),
            created_at=now - timedelta(days=days_ago),
            expires_at=now + timedelta(days=1),
            last_country=None,
        )

    monkeypatch.setattr(devices.db_client, "touch_trusted_device", touch)
    ctx = devices.SignInContext(ip=None, user_agent=UA, country=None, device_token="t")
    user = SimpleNamespace(id=1)

    monkeypatch.setattr(devices.db_client, "find_trusted_device", AsyncMock(return_value=granted(5)))
    assert await devices.find_trusted_device(user, ctx) is not None
    assert touched["expires_at"] - now > timedelta(days=29)  # slid to 30 days

    monkeypatch.setattr(devices.db_client, "find_trusted_device", AsyncMock(return_value=granted(80)))
    assert await devices.find_trusted_device(user, ctx) is not None
    assert touched["expires_at"] - now < timedelta(days=10, seconds=5)  # day-90 cap


# --- acceptance: revoking a device forces a code on that browser -----------


async def test_revoking_a_device_signs_that_browser_out_and_forces_otp(env):
    user = await env.make_user()
    async with env.browser() as a, env.browser() as b:
        a_session = await _sign_in(env, a, user, trust=True)
        b_session = await _sign_in(env, b, user, trust=False)

        listed = (await b.get("/auth/devices", headers=_bearer(b_session["token"]))).json()
        assert len(listed) == 1 and listed[0]["current"] is False
        assert listed[0]["label"] == "Chrome on macOS"

        res = await b.delete(f"/auth/devices/{listed[0]['id']}", headers=_bearer(b_session["token"]))
        assert res.status_code == 204

        # A's very next request is refused (Redis fast path), and so is its refresh.
        assert (await _me(a, a_session["token"])).status_code == 401
        refreshed = await a.post("/auth/token/refresh", json={"refresh_token": a_session["refresh_token"]})
        assert refreshed.status_code == 401
        # Signing in again on A asks for a code.
        assert (await _login(a, user.email)).json()["otp_required"] is True
        # B is untouched.
        assert (await _me(b, b_session["token"])).status_code == 200


async def test_cannot_revoke_someone_elses_device(env):
    owner, other = await env.make_user(), await env.make_user()
    async with env.browser() as a, env.browser() as b:
        await _sign_in(env, a, owner, trust=True)
        other_session = await _sign_in(env, b, other, trust=False)
        device = (await env.db.list_trusted_devices(owner.id))[0]
        res = await b.delete(f"/auth/devices/{device.id}", headers=_bearer(other_session["token"]))
        assert res.status_code == 404
        assert len(await env.db.list_trusted_devices(owner.id)) == 1


# --- acceptance: password change revokes other sessions and devices --------


async def test_password_change_revokes_other_sessions_and_devices(env):
    user = await env.make_user()
    async with env.browser() as a, env.browser() as b:
        a_session = await _sign_in(env, a, user, trust=True)
        b_session = await _sign_in(env, b, user, trust=True)

        res = await b.post(
            "/auth/change-password",
            json={"current_password": PASSWORD, "new_password": "new-password-2"},
            headers=_bearer(b_session["token"]),
        )
        assert res.status_code == 200

        assert (await _me(b, b_session["token"])).status_code == 200  # current stays
        assert (await _me(a, a_session["token"])).status_code == 401
        assert (
            await a.post("/auth/token/refresh", json={"refresh_token": a_session["refresh_token"]})
        ).status_code == 401
        assert await env.db.list_trusted_devices(user.id) == []
        # Both browsers need a code again.
        assert (await _login(a, user.email, "new-password-2")).json()["otp_required"] is True
        assert (await _login(b, user.email, "new-password-2")).json()["otp_required"] is True


async def test_revoke_all_keeps_current_session(env):
    user = await env.make_user()
    async with env.browser() as a, env.browser() as b:
        a_session = await _sign_in(env, a, user, trust=False)
        b_session = await _sign_in(env, b, user, trust=False)

        listed = (await b.get("/auth/sessions", headers=_bearer(b_session["token"]))).json()
        assert len(listed) == 2
        assert sorted(s["current"] for s in listed) == [False, True]

        res = await b.post("/auth/sessions/revoke-all", headers=_bearer(b_session["token"]))
        assert res.status_code == 204
        listed = (await b.get("/auth/sessions", headers=_bearer(b_session["token"]))).json()
        assert [s["current"] for s in listed] == [True]
        assert (await _me(a, a_session["token"])).status_code == 401


async def test_delete_one_session(env):
    user = await env.make_user()
    async with env.browser() as a, env.browser() as b:
        a_session = await _sign_in(env, a, user, trust=False)
        b_session = await _sign_in(env, b, user, trust=False)
        listed = (await b.get("/auth/sessions", headers=_bearer(b_session["token"]))).json()
        other = next(s for s in listed if not s["current"])
        assert (await b.delete(f"/auth/sessions/{other['id']}", headers=_bearer(b_session["token"]))).status_code == 204
        assert (await _me(a, a_session["token"])).status_code == 401
        assert (await b.delete(f"/auth/sessions/{uuid.uuid4()}", headers=_bearer(b_session["token"]))).status_code == 404


async def test_logout_revokes_the_session(env):
    user = await env.make_user()
    async with env.browser() as a:
        s = await _sign_in(env, a, user, trust=False)
        assert (await a.post("/auth/logout", json={"refresh_token": s["refresh_token"]})).status_code == 204
        assert (await _me(a, s["token"])).status_code == 401
        assert (await a.post("/auth/token/refresh", json={"refresh_token": s["refresh_token"]})).status_code == 401


# --- acceptance: refresh rotation, replay kills the family -----------------


async def test_refresh_rotates_and_replay_revokes_the_family(env, monkeypatch):
    monkeypatch.setattr(user_sessions, "REUSE_GRACE_SECONDS", -1)
    user = await env.make_user()
    async with env.browser() as a:
        s = await _sign_in(env, a, user, trust=False)
        r1 = s["refresh_token"]

        first = await a.post("/auth/token/refresh", json={"refresh_token": r1})
        assert first.status_code == 200
        r2, t2 = first.json()["refresh_token"], first.json()["token"]
        assert r2 != r1 and first.json()["expires_in"] == 900
        assert (await _me(a, t2)).status_code == 200

        second = await a.post("/auth/token/refresh", json={"refresh_token": r2})
        assert second.status_code == 200
        r3, t3 = second.json()["refresh_token"], second.json()["token"]

        replay = await a.post("/auth/token/refresh", json={"refresh_token": r1})
        assert replay.status_code == 401
        assert replay.json()["detail"]["code"] == "refresh_reused"

        # The whole family is gone: the newest refresh token and access token too.
        after = await a.post("/auth/token/refresh", json={"refresh_token": r3})
        assert after.json()["detail"]["code"] == "refresh_revoked"
        assert (await _me(a, t3)).status_code == 401
        assert (await _me(a, s["token"])).status_code == 401


async def test_parallel_refresh_inside_grace_does_not_revoke(env):
    user = await env.make_user()
    async with env.browser() as a:
        s = await _sign_in(env, a, user, trust=False)
        first = await a.post("/auth/token/refresh", json={"refresh_token": s["refresh_token"]})
        assert first.status_code == 200
        racing = await a.post("/auth/token/refresh", json={"refresh_token": s["refresh_token"]})
        assert racing.status_code == 401
        assert racing.json()["detail"]["code"] == "refresh_superseded"
        nxt = await a.post("/auth/token/refresh", json={"refresh_token": first.json()["refresh_token"]})
        assert nxt.status_code == 200


async def test_refresh_token_from_cookie_and_garbage(env):
    user = await env.make_user()
    async with env.browser() as a:
        s = await _sign_in(env, a, user, trust=False)
        a.cookies.set("42v_rt", s["refresh_token"])
        assert (await a.post("/auth/token/refresh", json={})).status_code == 200
        a.cookies.clear()
        bad = await a.post("/auth/token/refresh", json={"refresh_token": "nope"})
        assert bad.status_code == 401 and bad.json()["detail"]["code"] == "refresh_invalid"


async def test_disabled_user_cannot_refresh(env):
    user = await env.make_user()
    async with env.browser() as a:
        s = await _sign_in(env, a, user, trust=False)
        await env.db.set_user_active(user.id, False)
        res = await a.post("/auth/token/refresh", json={"refresh_token": s["refresh_token"]})
        assert res.status_code == 403


# --- acceptance: legacy 30-day JWTs keep working ---------------------------


async def test_legacy_jwt_is_accepted_until_sign_out_everywhere(env):
    user = await env.make_user()
    legacy = create_jwt_token(user.id, user.email)
    async with env.browser() as a, env.browser() as b:
        assert (await _me(a, legacy)).status_code == 200
        s = await _sign_in(env, b, user, trust=False)
        assert (await b.post("/auth/sessions/revoke-all", headers=_bearer(s["token"]))).status_code == 204
        assert (await _me(a, legacy)).status_code == 401
        assert (await _me(b, s["token"])).status_code == 200


async def test_legacy_jwt_can_change_password_and_is_then_retired(env):
    user = await env.make_user()
    legacy = create_jwt_token(user.id, user.email)
    async with env.browser() as a:
        res = await a.post(
            "/auth/change-password",
            json={"current_password": PASSWORD, "new_password": "new-password-2"},
            headers=_bearer(legacy),
        )
        assert res.status_code == 200
        assert (await _me(a, legacy)).status_code == 401


async def test_password_reset_token_is_not_an_access_token(env):
    user = await env.make_user()
    async with env.browser() as a:
        token = create_password_reset_token(user.id, user.password_hash)
        assert (await _me(a, token)).status_code == 401


# --- revoked-sid cache ---------------------------------------------------


async def test_redis_down_falls_back_to_the_database(env, monkeypatch):
    user = await env.make_user()
    async with env.browser() as a, env.browser() as b:
        live = await _sign_in(env, a, user, trust=False)
        dead = await _sign_in(env, b, user, trust=False)
        await b.post("/auth/logout", json={"refresh_token": dead["refresh_token"]})

        class Down:
            async def exists(self, *a):
                raise ConnectionError("redis down")

        monkeypatch.setattr(user_sessions, "_redis", lambda: Down())
        assert (await _me(a, live["token"])).status_code == 200
        assert (await _me(b, dead["token"])).status_code == 401


async def test_session_endpoints_reject_api_keys(env):
    user = await env.make_user()
    env.app.dependency_overrides[auth_depends.get_user] = lambda: user
    try:
        async with env.browser() as a:
            res = await a.get("/auth/sessions", headers={"X-API-Key": "k"})
            assert res.status_code == 403
    finally:
        env.app.dependency_overrides.clear()
