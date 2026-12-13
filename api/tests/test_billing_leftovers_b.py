"""Trial device cookie on auth signup paths, and trial emails (day 7/12/ended)."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api.routes.auth as auth_routes
from api.services import accounts
from api.services.auth import oauth, otp
from api.services.billing import emails
from api.tasks import billing_housekeeping as hk


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(accounts, "BILLING_DEVICE_COOKIE_SECRET", "s3cret")
    monkeypatch.setattr(auth_routes, "require_local_auth", lambda: None)
    app = FastAPI()
    app.include_router(auth_routes.router)
    app.dependency_overrides[auth_routes.require_local_auth] = lambda: None
    return TestClient(app)


def _verify(client):
    return client.post(
        "/auth/otp/verify", json={"challenge_id": "x", "code": "123456"}
    )


def test_cookie_helpers_reject_tampering(monkeypatch):
    monkeypatch.setattr(accounts, "BILLING_DEVICE_COOKIE_SECRET", "s3cret")
    dev, value = accounts.device_cookie(None)
    assert dev and accounts.read_device_cookie(value) == dev
    assert accounts.device_cookie(value) == (dev, None)
    tampered = "other." + value.split(".")[1]
    assert accounts.read_device_cookie(tampered) is None
    new_dev, new_value = accounts.device_cookie(tampered)
    assert new_dev != dev and new_value


def test_no_secret_means_no_device_token(monkeypatch):
    monkeypatch.setattr(accounts, "BILLING_DEVICE_COOKIE_SECRET", "")
    assert accounts.device_cookie("anything") == (None, None)


def test_otp_verify_sets_cookie_and_passes_ip_and_device(client, monkeypatch):
    verify = AsyncMock(
        return_value={
            "token": "t",
            "is_new_user": True,
            "user": {"id": 1, "email": "a@b.com"},
        }
    )
    monkeypatch.setattr(otp, "verify_challenge", verify)
    monkeypatch.setattr(auth_routes, "client_ip", lambda r: "1.2.3.4")
    res = _verify(client)
    kwargs = verify.await_args.kwargs
    assert kwargs["ip"] == "1.2.3.4" and kwargs["device_token"]
    set_cookie = res.headers["set-cookie"]
    assert "v42_tid=" in set_cookie and "HttpOnly" in set_cookie
    assert "SameSite=lax" in set_cookie and "Max-Age=31536000" in set_cookie
    # Same cookie sent back: same device, nothing new to set.
    value = set_cookie.split(";", 1)[0].split("=", 1)[1]
    client.cookies.set("v42_tid", value)
    res2 = _verify(client)
    assert verify.await_args.kwargs["device_token"] == kwargs["device_token"]
    assert "set-cookie" not in res2.headers


def test_oauth_callback_passes_ip_and_device(client, monkeypatch):
    cb = AsyncMock(return_value="http://ui/x")
    monkeypatch.setattr(oauth, "complete_callback", cb)
    client.get("/auth/oauth/google/callback", follow_redirects=False)
    assert cb.await_args.kwargs["device_token"]


# --- emails ----------------------------------------------------------------

NOW = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.mark.parametrize(
    "status,delta,kind",
    [
        ("trialing", timedelta(days=6), "day7"),
        ("trialing", timedelta(days=1), "day12"),
        ("trialing", timedelta(days=10), None),
        ("trialing", -timedelta(hours=1), "ended"),
        ("read_only", -timedelta(days=1), "ended"),
        ("trialing", -timedelta(days=5), None),
        ("active", timedelta(days=1), None),
    ],
)
def test_trial_email_kind(status, delta, kind):
    assert hk.trial_email_kind(status, NOW + delta, NOW) == kind


async def test_send_trial_email_once_and_never_raises(monkeypatch):
    seen = set()

    async def acquire(org, n, *, scope_key, window_seconds):
        if scope_key in seen:
            return False
        seen.add(scope_key)
        return True

    send = AsyncMock(side_effect=RuntimeError("smtp down"))
    monkeypatch.setattr(emails.rate_limiter, "acquire_token", acquire)
    monkeypatch.setattr(emails, "_recipient", AsyncMock(return_value="a@b.com"))
    monkeypatch.setattr(emails.email_service, "send_email", send)
    assert await emails.send_trial_email(1, "day7") is False  # failed, no raise
    assert await emails.send_trial_email(1, "day7") is False  # marker taken
    assert send.await_count == 1
    send.side_effect = None
    assert await emails.send_trial_email(1, "day12") is True
    assert send.await_args.args[1] == "Your 42Voice trial ends in 2 days"


async def test_send_trial_emails_swallows_db_errors(monkeypatch):
    class Boom:
        def async_session(self):
            raise RuntimeError("db down")

    monkeypatch.setattr(hk, "db_client", Boom())
    assert await hk.send_trial_emails() == 0
