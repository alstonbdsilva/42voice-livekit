"""Billing leftovers A: ledger-backed wallet, raising settle, capped text chat that needs minutes."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from arq import Retry
from fastapi import HTTPException

from api.routes import workflow_text_chat as route
from api.services.auth.session import auth_error
from api.services.plans import wallet
from api.tasks import workflow_completion


def _flag(monkeypatch, on):
    monkeypatch.setattr(wallet, "ledger_reads_enabled", AsyncMock(return_value=on))


@pytest.mark.asyncio
async def test_get_wallet_reads_ledger_when_flag_on(monkeypatch):
    _flag(monkeypatch, True)
    expiry = datetime.now(UTC)
    fake = SimpleNamespace(
        get_billing_state=AsyncMock(
            return_value={"has_paid": True, "minutes_remaining": 12, "next_expiry": expiry}
        ),
        get_wallet=AsyncMock(),
    )
    monkeypatch.setattr(wallet, "db_client", fake)
    res = await wallet.get_wallet(1)
    assert res == {
        "has_purchased": True,
        "minutes_remaining": 12.0,
        "next_expiry": expiry,
        "active_purchases": [],
    }
    fake.get_wallet.assert_not_called()


@pytest.mark.asyncio
async def test_get_wallet_old_path_when_flag_off(monkeypatch):
    _flag(monkeypatch, False)
    fake = SimpleNamespace(get_billing_state=AsyncMock(), get_wallet=AsyncMock(return_value={"x": 1}))
    monkeypatch.setattr(wallet, "db_client", fake)
    assert await wallet.get_wallet(1) == {"x": 1}
    fake.get_billing_state.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("on", [True, False])
async def test_deduct_completed_run_raises_only_on_ledger_path(monkeypatch, on):
    _flag(monkeypatch, on)
    fake = SimpleNamespace(get_workflow_run_by_id=AsyncMock(side_effect=RuntimeError("db down")))
    monkeypatch.setattr(wallet, "db_client", fake)
    if on:
        with pytest.raises(RuntimeError):
            await wallet.deduct_completed_run(5)
    else:
        await wallet.deduct_completed_run(5)  # swallowed, as before


@pytest.mark.asyncio
async def test_completion_task_retries_before_other_work(monkeypatch):
    monkeypatch.setattr(
        workflow_completion, "deduct_completed_run", AsyncMock(side_effect=RuntimeError("x"))
    )
    integrations = AsyncMock()
    monkeypatch.setattr(workflow_completion, "run_integrations_post_workflow_run", integrations)
    with pytest.raises(Retry):
        await workflow_completion.process_workflow_completion({"job_try": 2}, 7)
    integrations.assert_not_called()


class FakeRedis:
    def __init__(self):
        self.n = 0

    async def incr(self, key):
        self.n += 1
        return self.n

    async def expire(self, key, ttl):
        pass


def _user(superuser=False):
    return SimpleNamespace(is_superuser=superuser, selected_organization_id=9)


@pytest.mark.asyncio
async def test_daily_cap(monkeypatch):
    monkeypatch.setenv("TEXT_CHAT_DAILY_CAP", "2")
    redis = FakeRedis()
    monkeypatch.setattr(route.rate_limiter, "_get_redis", AsyncMock(return_value=redis))
    await route._enforce_daily_cap(_user())
    await route._enforce_daily_cap(_user())
    with pytest.raises(HTTPException) as exc:
        await route._enforce_daily_cap(_user())
    assert exc.value.status_code == 429
    assert exc.value.detail["code"] == "text_chat_daily_cap"
    await route._enforce_daily_cap(_user(superuser=True))  # exempt
    assert redis.n == 3


@pytest.mark.asyncio
async def test_daily_cap_fails_open_on_redis_error(monkeypatch):
    monkeypatch.setattr(route.rate_limiter, "_get_redis", AsyncMock(side_effect=OSError("down")))
    await route._enforce_daily_cap(_user())


@pytest.mark.asyncio
async def test_text_chat_gate_requires_minutes_and_blocks_read_only(monkeypatch):
    authorize = AsyncMock(return_value=SimpleNamespace(has_quota=True, error_message=""))
    monkeypatch.setattr(route, "authorize_workflow_run_start", authorize)
    monkeypatch.setattr(route, "require_billing_write", AsyncMock())
    monkeypatch.setattr(route, "_enforce_daily_cap", AsyncMock())
    await route._ensure_text_chat_quota(_user(), 1, 2)
    assert authorize.call_args.kwargs["require_minutes"] is True

    monkeypatch.setattr(
        route,
        "require_billing_write",
        AsyncMock(side_effect=auth_error(402, "billing_read_only", "Trial ended")),
    )
    with pytest.raises(HTTPException) as exc:
        await route._ensure_text_chat_quota(_user(), 1, 2)
    assert exc.value.status_code == 402
    assert exc.value.detail["code"] == "billing_read_only"
