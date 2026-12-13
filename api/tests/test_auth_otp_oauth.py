"""Email-code signup/sign-in, OAuth sign-in and the sign-in rate limits.

Mock-based like test_auth_routes.py: the DB, Redis and the provider are faked.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlparse

import jwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api.routes.auth as auth_routes
from api.routes.auth import router
from api.db.user_client import DuplicateEmailError
from api.services import accounts
from api.services.auth import depends as auth_depends
from api.services.auth import oauth, otp, rate_limits, user_sessions


def _user(**overrides):
    values = dict(
        id=7,
        email="a@example.com",
        first_name=None,
        last_name=None,
        full_name="A",
        selected_organization_id=None,
        provider_id="oss_1",
        is_superuser=False,
        is_active=True,
        role="normal_user",
        must_change_password=False,
        password_hash=None,
        email_verified_at=datetime.now(UTC),
    )
    values.update(overrides)
    return SimpleNamespace(**values)


class FakeChallenges:
    """In-memory stand-in for the auth_otp_challenges queries."""

    def __init__(self):
        self.rows = {}

    async def create_otp_challenge(self, *, challenge_id, **kwargs):
        self.rows[challenge_id] = SimpleNamespace(
            id=challenge_id, attempts=0, max_attempts=5, consumed_at=None, **kwargs
        )

    async def get_otp_challenge(self, challenge_id):
        row = self.rows.get(challenge_id)
        return SimpleNamespace(**vars(row)) if row else None

    async def claim_otp_attempt(self, challenge_id):
        row = self.rows.get(challenge_id)
        if (
            row is None
            or row.consumed_at is not None
            or row.expires_at <= datetime.now(UTC)
            or row.attempts >= row.max_attempts
        ):
            return None
        row.attempts += 1
        return row.attempts

    async def consume_otp_challenge(self, challenge_id):
        row = self.rows[challenge_id]
        if row.consumed_at is not None:
            return False
        row.consumed_at = datetime.now(UTC)
        return True


class FakeRedis:
    def __init__(self):
        self.store = {}

    async def set(self, key, value, ex=None):
        self.store[key] = value

    async def getdel(self, key):
        return self.store.pop(key, None)


@pytest.fixture
def env(monkeypatch):
    """Local auth with every external dependency faked."""
    db = otp.db_client
    challenges = FakeChallenges()
    sent = []
    calls = {}

    async def send_otp_email(email, code):
        sent.append((email, code))
        return True

    async def create_user(**kwargs):
        calls["user"] = kwargs
        return _user(
            email=kwargs["email"],
            full_name=kwargs["name"],
            role=kwargs["role"],
            email_verified_at=kwargs["email_verified_at"],
        )

    async def create_org(**kwargs):
        calls["org"] = kwargs
        return SimpleNamespace(id=42), True

    monkeypatch.setattr(auth_depends, "AUTH_PROVIDER", "local")
    monkeypatch.setattr(auth_routes, "ENABLE_SIGNUP", True)
    monkeypatch.setattr(oauth, "ENABLE_SIGNUP", True)
    for name in (
        "create_otp_challenge",
        "get_otp_challenge",
        "claim_otp_attempt",
        "consume_otp_challenge",
    ):
        monkeypatch.setattr(db, name, getattr(challenges, name))
    monkeypatch.setattr(db, "get_user_by_email", AsyncMock(return_value=None))
    monkeypatch.setattr(db, "get_user_by_id", AsyncMock(return_value=None))
    monkeypatch.setattr(db, "get_organization_by_id", AsyncMock(return_value=None))
    monkeypatch.setattr(db, "mark_user_email_verified", AsyncMock())
    monkeypatch.setattr(db, "create_user_with_email", create_user)
    monkeypatch.setattr(db, "get_or_create_organization_by_provider_id", create_org)
    monkeypatch.setattr(db, "add_user_to_organization", AsyncMock())
    monkeypatch.setattr(db, "update_user_selected_organization", AsyncMock())
    monkeypatch.setattr(accounts, "ensure_organization_bootstrapped", AsyncMock())
    monkeypatch.setattr(accounts, "start_trial", AsyncMock())
    monkeypatch.setattr(accounts, "capture_event", lambda **kwargs: None)
    monkeypatch.setattr(otp, "send_otp_email", send_otp_email)
    monkeypatch.setattr(otp, "hash_password", lambda p: "hashed")
    monkeypatch.setattr(
        user_sessions,
        "start_session",
        AsyncMock(
            return_value={"token": "jwt", "expires_in": 900, "refresh_token": "rt"}
        ),
    )
    # The trusted-device step is covered by test_auth_sessions.py.
    monkeypatch.setattr(otp, "AUTH_SIGNIN_OTP_REQUIRED", False)
    limiter = rate_limits.rate_limiter
    monkeypatch.setattr(limiter, "acquire_token", AsyncMock(return_value=True))
    monkeypatch.setattr(limiter, "is_rate_limited", AsyncMock(return_value=False))
    monkeypatch.setattr(
        limiter, "get_next_available_slot", AsyncMock(return_value=120.2)
    )

    app = FastAPI()
    app.include_router(router)
    return SimpleNamespace(
        client=TestClient(app),
        db=db,
        challenges=challenges,
        sent=sent,
        calls=calls,
    )


def _wrong(code: str) -> str:
    return f"{(int(code) + 1) % 1_000_000:06d}"


def _start_signin(env, email="a@example.com"):
    env.db.get_user_by_email.return_value = _user(email=email)
    response = env.client.post(
        "/auth/otp/start", json={"email": email, "purpose": "signin"}
    )
    assert response.status_code == 200
    return response.json()["challenge_id"], env.sent[-1][1]


def _verify(env, challenge_id, code):
    return env.client.post(
        "/auth/otp/verify", json={"challenge_id": challenge_id, "code": code}
    )


# --- OTP -------------------------------------------------------------------


def test_signup_verify_creates_verified_normal_user_in_customer_org(env):
    response = env.client.post(
        "/auth/signup",
        json={
            "email": "New@Example.com",
            "password": "password123",
            "name": "A",
            "role": "partner_admin",
            "is_superuser": True,
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["verification_required"] is True
    assert body["expires_in"] == 600
    assert "user" not in env.calls  # no user until the code is verified
    assert env.sent[0][0] == "new@example.com"

    verified = _verify(env, body["challenge_id"], env.sent[0][1])

    assert verified.status_code == 200
    data = verified.json()
    assert data["is_new_user"] is True
    assert data["token"] == "jwt"
    assert data["user"]["role"] == "normal_user"
    assert data["user"]["organization_id"] == 42
    assert env.calls["user"]["role"] == "normal_user"
    assert env.calls["user"]["password_hash"] == "hashed"
    assert env.calls["user"]["email_verified_at"] is not None
    assert env.calls["org"]["org_type"] == "customer"


def test_otp_signup_without_password_creates_passwordless_user(env):
    response = env.client.post(
        "/auth/otp/start", json={"email": "b@example.com", "purpose": "signup"}
    )
    verified = _verify(env, response.json()["challenge_id"], env.sent[0][1])

    assert verified.status_code == 200
    assert env.calls["user"]["password_hash"] is None


def test_signup_email_taken(env):
    env.db.get_user_by_email.return_value = _user()

    for path, body in (
        ("/auth/signup", {"email": "a@example.com", "password": "password123"}),
        ("/auth/otp/start", {"email": "a@example.com", "purpose": "signup"}),
    ):
        response = env.client.post(path, json=body)
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "email_taken"
    assert env.sent == []


def test_verify_rechecks_email_taken(env):
    response = env.client.post(
        "/auth/otp/start", json={"email": "c@example.com", "purpose": "signup"}
    )
    env.db.get_user_by_email.return_value = _user(email="c@example.com")

    verified = _verify(env, response.json()["challenge_id"], env.sent[0][1])

    assert verified.status_code == 409
    assert verified.json()["detail"]["code"] == "email_taken"
    assert "user" not in env.calls


def test_otp_signup_respects_enable_signup(env, monkeypatch):
    monkeypatch.setattr(auth_routes, "ENABLE_SIGNUP", False)

    response = env.client.post(
        "/auth/otp/start", json={"email": "d@example.com", "purpose": "signup"}
    )

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "signup_disabled"


def test_signin_existing_user(env):
    challenge_id, code = _start_signin(env)

    response = _verify(env, challenge_id, code)

    assert response.status_code == 200
    assert response.json()["is_new_user"] is False
    assert response.json()["user"]["id"] == 7


def test_signin_unknown_email_returns_200_and_sends_nothing(env):
    response = env.client.post(
        "/auth/otp/start", json={"email": "ghost@example.com", "purpose": "signin"}
    )

    assert response.status_code == 200
    assert set(response.json()) == {"challenge_id", "expires_in", "resend_after"}
    assert env.sent == []
    # Behaves like a real challenge, but no 6-digit code matches it.
    wrong = _verify(env, response.json()["challenge_id"], "000000")
    assert wrong.status_code == 400
    assert wrong.json()["detail"]["attempts_left"] == 4


def test_signin_disabled_user_gets_no_email(env):
    env.db.get_user_by_email.return_value = _user(is_active=False)

    response = env.client.post(
        "/auth/otp/start", json={"email": "a@example.com", "purpose": "signin"}
    )

    assert response.status_code == 200
    assert env.sent == []


def test_expired_code(env):
    challenge_id, code = _start_signin(env)
    for row in env.challenges.rows.values():
        row.expires_at = datetime.now(UTC) - timedelta(seconds=1)

    response = _verify(env, challenge_id, code)

    assert response.status_code == 410
    assert response.json()["detail"]["code"] == "otp_expired"


def test_consumed_code_cannot_be_replayed(env):
    challenge_id, code = _start_signin(env)
    assert _verify(env, challenge_id, code).status_code == 200

    replay = _verify(env, challenge_id, code)

    assert replay.status_code == 400
    assert replay.json()["detail"] == {
        "code": "otp_invalid",
        "message": "That code is not right.",
        "attempts_left": 0,
    }


def test_unknown_or_garbage_challenge_is_otp_invalid(env):
    for challenge_id in ("not-a-uuid", "6f1c2a7e-0000-4000-8000-000000000000"):
        response = _verify(env, challenge_id, "123456")
        assert response.status_code == 400
        assert response.json()["detail"]["code"] == "otp_invalid"
        assert response.json()["detail"]["attempts_left"] == 0


def test_wrong_codes_count_down_then_lock(env):
    challenge_id, code = _start_signin(env)

    for expected_left in (4, 3, 2, 1):
        response = _verify(env, challenge_id, _wrong(code))
        assert response.status_code == 400
        assert response.json()["detail"]["attempts_left"] == expected_left

    fifth = _verify(env, challenge_id, _wrong(code))
    assert fifth.status_code == 423
    assert fifth.json()["detail"]["code"] == "otp_locked"
    # Even the right code no longer works.
    assert _verify(env, challenge_id, code).status_code == 423


# --- Rate limits -------------------------------------------------------------


def test_code_requests_rate_limited(env):
    rate_limits.rate_limiter.acquire_token.return_value = False

    otp_start = env.client.post(
        "/auth/otp/start", json={"email": "a@example.com", "purpose": "signin"}
    )
    signup = env.client.post(
        "/auth/signup", json={"email": "a@example.com", "password": "password123"}
    )

    assert otp_start.status_code == 429
    assert otp_start.json()["detail"]["code"] == "otp_rate_limited"
    assert otp_start.json()["detail"]["retry_after"] == 121
    assert otp_start.headers["retry-after"] == "121"
    assert signup.status_code == 429
    assert signup.json()["detail"]["code"] == "rate_limited"
    assert env.sent == []


def test_login_rate_limited_before_password_check(env):
    rate_limits.rate_limiter.is_rate_limited.return_value = True

    response = env.client.post(
        "/auth/login", json={"email": "a@example.com", "password": "password123"}
    )

    assert response.status_code == 429
    assert response.json()["detail"]["code"] == "rate_limited"
    env.db.get_user_by_email.assert_not_awaited()


def test_failed_login_is_recorded(env):
    response = env.client.post(
        "/auth/login", json={"email": "a@example.com", "password": "password123"}
    )

    assert response.status_code == 401
    rate_limits.rate_limiter.acquire_token.assert_awaited_once()




def test_verify_budget_exhausted_locks_before_spending_an_attempt(env):
    challenge_id, code = _start_signin(env)
    rate_limits.rate_limiter.is_rate_limited.return_value = True

    response = _verify(env, challenge_id, code)

    assert response.status_code == 423
    assert response.json()["detail"]["code"] == "otp_locked"
    assert all(row.attempts == 0 for row in env.challenges.rows.values())


# --- Pre-account hijack / superusers (OTP) ----------------------------------


def test_first_code_signin_clears_unproven_password(env):
    challenge_id, code = _start_signin(env)
    env.db.get_user_by_email.return_value = _user(
        email_verified_at=None, password_hash="squatter-hash"
    )

    response = _verify(env, challenge_id, code)

    assert response.status_code == 200
    env.db.mark_user_email_verified.assert_awaited_once_with(7, clear_password=True)


def test_verified_user_password_is_kept(env):
    challenge_id, code = _start_signin(env)
    env.db.get_user_by_email.return_value = _user(password_hash="real-hash")

    assert _verify(env, challenge_id, code).status_code == 200
    env.db.mark_user_email_verified.assert_not_awaited()


def test_superuser_cannot_use_email_code(env):
    env.db.get_user_by_email.return_value = _user(is_superuser=True)

    response = env.client.post(
        "/auth/otp/start", json={"email": "a@example.com", "purpose": "signin"}
    )

    assert response.status_code == 200
    assert env.sent == []


def test_duplicate_email_at_create_is_email_taken(env, monkeypatch):
    response = env.client.post(
        "/auth/otp/start", json={"email": "e@example.com", "purpose": "signup"}
    )
    monkeypatch.setattr(
        env.db,
        "create_user_with_email",
        AsyncMock(side_effect=DuplicateEmailError("e@example.com")),
    )

    verified = _verify(env, response.json()["challenge_id"], env.sent[0][1])

    assert verified.status_code == 409
    assert verified.json()["detail"]["code"] == "email_taken"


# --- OAuth -------------------------------------------------------------------

JWT_KEY = "test-key-signature-is-not-checked-000"


@pytest.fixture
def oauth_env(env, monkeypatch):
    redis = FakeRedis()
    monkeypatch.setattr(oauth, "_redis", AsyncMock(return_value=redis))
    monkeypatch.setattr(oauth, "UI_APP_URL", "http://ui")
    monkeypatch.setattr(oauth, "GOOGLE_OAUTH_CLIENT_ID", "gid")
    monkeypatch.setattr(oauth, "GOOGLE_OAUTH_CLIENT_SECRET", "gsecret")
    monkeypatch.setattr(oauth, "MICROSOFT_OAUTH_CLIENT_ID", "mid")
    monkeypatch.setattr(oauth, "MICROSOFT_OAUTH_CLIENT_SECRET", "msecret")
    monkeypatch.setattr(oauth, "MICROSOFT_OAUTH_TENANT", "common")
    monkeypatch.setattr(env.db, "get_user_identity", AsyncMock(return_value=None))
    monkeypatch.setattr(env.db, "create_user_identity", AsyncMock(return_value=True))
    env.redis = redis
    return env


def _oauth_start(env, provider="google", return_to="/dashboard"):
    response = env.client.get(
        f"/auth/oauth/{provider}/start",
        params={"return_to": return_to},
        follow_redirects=False,
    )
    assert response.status_code == 302
    query = parse_qs(urlparse(response.headers["location"]).query)
    set_cookie = response.headers["set-cookie"]
    cookie = set_cookie.split(";", 1)[0].split("=", 1)[1]
    return SimpleNamespace(
        state=query["state"][0],
        nonce=query["nonce"][0],
        cookie=cookie,
        set_cookie=set_cookie,
    )


def _oauth_callback(env, started, provider="google", state=None, cookie="same"):
    cookie = started.cookie if cookie == "same" else cookie
    # Sent by hand: the cookie's Path is the mounted /api/v1/... prefix.
    headers = {"Cookie": f"{oauth.STATE_COOKIE_NAME}={cookie}"} if cookie else {}
    response = env.client.get(
        f"/auth/oauth/{provider}/callback",
        params={"code": "provider-code", "state": state or started.state},
        headers=headers,
        follow_redirects=False,
    )
    assert response.status_code == 302
    location = urlparse(response.headers["location"])
    return location, parse_qs(location.query)


def _fake_token_endpoint(monkeypatch, claims):
    """Replace the httpx token POST; the id_token's signature isn't checked."""
    posted = []

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"id_token": jwt.encode(claims, JWT_KEY, algorithm="HS256")}

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, data):
            posted.append((url, data))
            return Response()

    monkeypatch.setattr(oauth.httpx, "AsyncClient", Client)
    return posted


def _claims(monkeypatch, claims):
    """Skip the token exchange and return fixed, already-checked claims."""
    monkeypatch.setattr(oauth, "_exchange_code", AsyncMock(return_value=claims))


def test_providers_report_configuration(oauth_env, monkeypatch):
    monkeypatch.setattr(oauth, "MICROSOFT_OAUTH_CLIENT_ID", "")

    response = oauth_env.client.get("/auth/oauth/providers")

    assert response.json() == {"google": True, "microsoft": False}
    assert oauth_env.client.get(
        "/auth/oauth/microsoft/start", follow_redirects=False
    ).status_code == 404


def test_start_sets_hashed_state_cookie(oauth_env):
    started = _oauth_start(oauth_env)

    assert started.cookie == oauth.state_cookie_value(started.state)
    attributes = started.set_cookie.lower()
    assert "httponly" in attributes
    assert "samesite=lax" in attributes
    assert "max-age=600" in attributes
    assert "path=/api/v1/auth/oauth" in attributes


def test_oauth_state_mismatch(oauth_env):
    started = _oauth_start(oauth_env)

    location, query = _oauth_callback(oauth_env, started, state="forged-state")

    assert location.path == "/auth/login"
    assert query["error"] == ["oauth_state_mismatch"]


@pytest.mark.parametrize("cookie", ["0" * 64, None])
def test_oauth_csrf_cookie_mismatch(oauth_env, monkeypatch, cookie):
    _claims(monkeypatch, {"sub": "g", "email": "x@y.z"})
    started = _oauth_start(oauth_env)

    _, query = _oauth_callback(oauth_env, started, cookie=cookie)

    assert query["error"] == ["oauth_state_mismatch"]
    oauth._exchange_code.assert_not_awaited()


def test_disallowed_return_to_becomes_root(oauth_env):
    started = _oauth_start(oauth_env, return_to="//evil.example.com/x")

    stored = oauth_env.redis.store[f"auth:oauth:state:{started.state}"]
    assert '"return_to": "/"' in stored
    for bad in ("https://evil.example.com", "/\\evil", "/\t/evil", "", None):
        assert oauth.safe_return_to(bad) == "/"
    assert oauth.safe_return_to("/workflows?x=1") == "/workflows?x=1"


def _google_claims(nonce, **overrides):
    claims = {
        "iss": "https://accounts.google.com",
        "aud": "gid",
        "sub": "g-1",
        "nonce": nonce,
        "email": "new@example.com",
        "email_verified": True,
        "name": "New Person",
    }
    claims.update(overrides)
    return claims


def _microsoft_claims(nonce, tid="tenant-1", iss_tid=None, **overrides):
    claims = {
        "iss": f"https://login.microsoftonline.com/{iss_tid or tid}/v2.0",
        "tid": tid,
        "aud": "mid",
        "sub": "m-1",
        "nonce": nonce,
        "email": "new@example.com",
        "xms_edov": True,
    }
    claims.update(overrides)
    return claims


def test_valid_google_id_token_creates_account(oauth_env, monkeypatch):
    started = _oauth_start(oauth_env)
    posted = _fake_token_endpoint(monkeypatch, _google_claims(started.nonce))

    location, query = _oauth_callback(oauth_env, started)

    assert location.path == "/auth/oauth/complete"
    assert posted[0][0] == "https://oauth2.googleapis.com/token"
    assert posted[0][1]["code_verifier"]
    assert oauth_env.calls["user"]["role"] == "normal_user"
    assert oauth_env.calls["user"]["password_hash"] is None
    exchange = oauth_env.client.post(
        "/auth/oauth/exchange", json={"code": query["code"][0]}
    )
    assert exchange.json()["is_new_user"] is True
    assert exchange.json()["user"]["organization_id"] == 42


@pytest.mark.parametrize(
    "provider, bad_claims",
    [
        ("google", lambda n: _google_claims(n, aud="someone-else")),
        ("google", lambda n: _google_claims("replayed-nonce")),
        ("google", lambda n: _google_claims(n, iss="https://evil.example.com")),
        ("microsoft", lambda n: _microsoft_claims(n, tid="t1", iss_tid="t2")),
    ],
    ids=["wrong_aud", "wrong_nonce", "google_iss", "microsoft_iss_tid"],
)
def test_id_token_checks_reject(oauth_env, monkeypatch, provider, bad_claims):
    started = _oauth_start(oauth_env, provider=provider)
    _fake_token_endpoint(monkeypatch, bad_claims(started.nonce))

    _, query = _oauth_callback(oauth_env, started, provider=provider)

    assert query["error"] == ["oauth_failed"]
    assert "user" not in oauth_env.calls


def test_microsoft_tenant_pin_mismatch(oauth_env, monkeypatch):
    monkeypatch.setattr(oauth, "MICROSOFT_OAUTH_TENANT", "pinned-tenant")
    started = _oauth_start(oauth_env, provider="microsoft")
    _fake_token_endpoint(monkeypatch, _microsoft_claims(started.nonce, tid="other"))

    _, query = _oauth_callback(oauth_env, started, provider="microsoft")

    assert query["error"] == ["oauth_failed"]
    assert "user" not in oauth_env.calls


def test_google_links_existing_user_by_verified_email_and_keeps_role(
    oauth_env, monkeypatch
):
    partner = _user(id=9, email="p@example.com", role="partner_admin")
    oauth_env.db.get_user_by_email.return_value = partner
    create_account = AsyncMock()
    monkeypatch.setattr(oauth, "create_self_signup_account", create_account)
    _claims(monkeypatch, {"sub": "g-123", "email": "P@example.com", "email_verified": True})
    started = _oauth_start(oauth_env)

    location, query = _oauth_callback(oauth_env, started)

    assert location.path == "/auth/oauth/complete"
    assert query["return_to"] == ["/dashboard"]
    oauth_env.db.create_user_identity.assert_awaited_once_with(
        user_id=9, provider="google", provider_subject="g-123", email="p@example.com"
    )
    create_account.assert_not_awaited()

    exchange = oauth_env.client.post(
        "/auth/oauth/exchange", json={"code": query["code"][0]}
    )
    assert exchange.status_code == 200
    assert exchange.json()["user"]["role"] == "partner_admin"
    assert exchange.json()["is_new_user"] is False

    # The one-time code works once.
    again = oauth_env.client.post(
        "/auth/oauth/exchange", json={"code": query["code"][0]}
    )
    assert again.status_code == 400
    assert again.json()["detail"]["code"] == "oauth_code_invalid"


def test_unverified_local_account_is_not_linked(oauth_env, monkeypatch):
    oauth_env.db.get_user_by_email.return_value = _user(
        email_verified_at=None, password_hash="squatter-hash"
    )
    _claims(monkeypatch, {"sub": "g-5", "email": "a@example.com", "email_verified": True})
    started = _oauth_start(oauth_env)

    _, query = _oauth_callback(oauth_env, started)

    assert query["error"] == ["account_unverified"]
    oauth_env.db.create_user_identity.assert_not_awaited()


def test_superadmin_links_by_verified_email(oauth_env, monkeypatch):
    oauth_env.db.get_user_by_email.return_value = _user(
        id=3, is_superuser=True, role="super_admin"
    )
    _claims(monkeypatch, {"sub": "g-6", "email": "a@example.com", "email_verified": True})
    started = _oauth_start(oauth_env)

    location, query = _oauth_callback(oauth_env, started)

    assert location.path == "/auth/oauth/complete"
    assert "error" not in query
    oauth_env.db.create_user_identity.assert_awaited_once_with(
        user_id=3, provider="google", provider_subject="g-6", email="a@example.com"
    )


def test_superadmin_with_linked_identity_signs_in(oauth_env, monkeypatch):
    oauth_env.db.get_user_identity.return_value = SimpleNamespace(user_id=3)
    oauth_env.db.get_user_by_id.return_value = _user(id=3, is_superuser=True)
    _claims(monkeypatch, {"sub": "g-6", "email": None})
    started = _oauth_start(oauth_env)

    location, query = _oauth_callback(oauth_env, started)

    assert location.path == "/auth/oauth/complete"
    assert "error" not in query


def test_developer_is_not_linked_by_email(oauth_env, monkeypatch):
    oauth_env.db.get_user_by_email.return_value = _user(
        is_superuser=True, is_developer=True
    )
    _claims(monkeypatch, {"sub": "g-6", "email": "a@example.com", "email_verified": True})
    started = _oauth_start(oauth_env)

    _, query = _oauth_callback(oauth_env, started)

    assert query["error"] == ["developer_password_only"]
    oauth_env.db.create_user_identity.assert_not_awaited()


def test_developer_with_linked_identity_is_refused(oauth_env, monkeypatch):
    oauth_env.db.get_user_identity.return_value = SimpleNamespace(user_id=3)
    oauth_env.db.get_user_by_id.return_value = _user(
        id=3, is_superuser=True, is_developer=True
    )
    _claims(monkeypatch, {"sub": "g-6", "email": None})
    started = _oauth_start(oauth_env)

    _, query = _oauth_callback(oauth_env, started)

    assert query["error"] == ["developer_password_only"]


def test_superadmin_unverified_email_is_refused(oauth_env, monkeypatch):
    oauth_env.db.get_user_by_email.return_value = _user(is_superuser=True)
    _claims(monkeypatch, {"sub": "g-6", "email": "a@example.com", "email_verified": False})
    started = _oauth_start(oauth_env)

    _, query = _oauth_callback(oauth_env, started)

    assert query["error"] == ["email_unverified_at_provider"]
    oauth_env.db.create_user_identity.assert_not_awaited()


def test_disabled_user_via_existing_identity(oauth_env, monkeypatch):
    oauth_env.db.get_user_identity.return_value = SimpleNamespace(user_id=9)
    oauth_env.db.get_user_by_id.return_value = _user(id=9, is_active=False)
    _claims(monkeypatch, {"sub": "g-7", "email": None})
    started = _oauth_start(oauth_env)

    _, query = _oauth_callback(oauth_env, started)

    assert query["error"] == ["account_disabled"]


def test_disabled_user_is_not_linked(oauth_env, monkeypatch):
    oauth_env.db.get_user_by_email.return_value = _user(is_active=False)
    _claims(monkeypatch, {"sub": "g-8", "email": "a@example.com", "email_verified": True})
    started = _oauth_start(oauth_env)

    _, query = _oauth_callback(oauth_env, started)

    assert query["error"] == ["account_disabled"]
    oauth_env.db.create_user_identity.assert_not_awaited()


def test_parallel_first_link_uses_the_identity_owner(oauth_env, monkeypatch):
    oauth_env.db.get_user_by_email.return_value = _user(id=9, email="p@example.com")
    oauth_env.db.create_user_identity.return_value = False
    oauth_env.db.get_user_identity.side_effect = [None, SimpleNamespace(user_id=11)]
    oauth_env.db.get_user_by_id.return_value = _user(id=11, email="p@example.com")
    _claims(monkeypatch, {"sub": "g-9", "email": "p@example.com", "email_verified": True})
    started = _oauth_start(oauth_env)

    _, query = _oauth_callback(oauth_env, started)
    exchange = oauth_env.client.post(
        "/auth/oauth/exchange", json={"code": query["code"][0]}
    )

    assert exchange.json()["user"]["id"] == 11


def test_microsoft_unverified_email_does_not_link(oauth_env, monkeypatch):
    oauth_env.db.get_user_by_email.return_value = _user(email="victim@corp.com")
    _claims(
        monkeypatch,
        {"sub": "ms-1", "tid": "attacker-tenant-id", "email": "victim@corp.com"},
    )
    started = _oauth_start(oauth_env, provider="microsoft")

    _, query = _oauth_callback(oauth_env, started, provider="microsoft")

    assert query["error"] == ["email_unverified_at_provider"]
    oauth_env.db.create_user_identity.assert_not_awaited()
    oauth_env.db.get_user_by_email.assert_not_awaited()


def test_microsoft_email_trust_rules():
    personal = {"sub": "s", "tid": oauth.MICROSOFT_CONSUMER_TENANT_ID, "email": "a@b.c"}
    edov = {"sub": "s", "tid": "t", "email": "a@b.c", "xms_edov": True}
    work = {"sub": "s", "tid": "t", "email": "a@b.c"}
    assert oauth.identity_from_claims("microsoft", personal)[2] is True
    assert oauth.identity_from_claims("microsoft", edov)[2] is True
    assert oauth.identity_from_claims("microsoft", work)[2] is False


def test_oauth_new_user_blocked_when_signup_disabled(oauth_env, monkeypatch):
    monkeypatch.setattr(oauth, "ENABLE_SIGNUP", False)
    _claims(monkeypatch, {"sub": "g-10", "email": "n@example.com", "email_verified": True})
    started = _oauth_start(oauth_env)

    _, query = _oauth_callback(oauth_env, started)

    assert query["error"] == ["signup_disabled"]
    assert "user" not in oauth_env.calls


def test_oauth_on_untrusted_browser_asks_for_code(oauth_env, monkeypatch):
    """Phase 2: OAuth also goes through the trusted-device check."""
    monkeypatch.setattr(otp, "AUTH_SIGNIN_OTP_REQUIRED", True)
    started = _oauth_start(oauth_env)
    _fake_token_endpoint(monkeypatch, _google_claims(started.nonce))

    _, query = _oauth_callback(oauth_env, started)
    exchange = oauth_env.client.post(
        "/auth/oauth/exchange", json={"code": query["code"][0]}
    )

    body = exchange.json()
    assert exchange.status_code == 200
    assert body["otp_required"] is True and "token" not in body
    assert oauth_env.sent[-1][0] == "new@example.com"
    user_sessions.start_session.assert_not_awaited()
