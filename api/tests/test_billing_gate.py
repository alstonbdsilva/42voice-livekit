"""Billing slice 5: gate cutover (reserve at start, settle at end, release on
failure) against a real Postgres, plus the campaign pause fix."""

import asyncio
import random
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from api.db.billing_ledger_client import BillingLedgerClient
from api.db.models import OrganizationModel
from api.services import quota_service
from api.services.campaign import campaign_call_dispatcher as dispatcher_mod
from api.services.campaign.campaign_call_dispatcher import CampaignCallDispatcher
from api.services.plans import wallet

FUTURE = datetime.now(UTC) + timedelta(days=30)


class Facade(BillingLedgerClient):
    """Real ledger + stubbed everything else the gate touches."""

    legacy_wallet = {"minutes_remaining": 0, "has_purchased": False}
    run_seconds = 0
    legacy_called = False
    deducted = False
    org_id = 0

    async def get_wallet(self, org_id):
        self.legacy_called = True
        return self.legacy_wallet

    async def deduct_usage(self, *a, **k):
        self.deducted = True
        return 1

    async def get_workflow_run_by_id(self, run_id):
        return SimpleNamespace(
            mode="twilio",
            usage_info={"call_duration_seconds": self.run_seconds},
            workflow=SimpleNamespace(
                organization_id=self.org_id, user=SimpleNamespace(is_superuser=False)
            ),
        )

    async def get_workflow(self, workflow_id, organization_id=None):
        return SimpleNamespace(
            id=workflow_id, user_id=1, workflow_configurations={"max_call_duration": 300}
        )

    async def get_user_by_id(self, uid):
        return SimpleNamespace(id=uid, is_superuser=False)

    async def get_workflow_run(self, run_id, organization_id=None):
        return SimpleNamespace(id=run_id, workflow_id=10, definition=None)


@pytest.fixture
async def db(test_engine, monkeypatch):
    client = Facade()
    for mod in (wallet, quota_service):
        monkeypatch.setattr(mod, "db_client", client)
    monkeypatch.setattr(quota_service, "DEPLOYMENT_MODE", "oss")
    monkeypatch.setattr(quota_service, "record_blocked_call", AsyncMock())
    monkeypatch.setattr(
        quota_service,
        "get_effective_ai_model_configuration_for_workflow",
        AsyncMock(return_value={}),
    )
    async with client.async_session() as s:
        org = OrganizationModel(provider_id=f"gate-org-{uuid.uuid4().hex}")
        s.add(org)
        await s.flush()
        client.org_id = org.id
        await s.commit()
    yield client
    await client.engine.dispose()


def flag(monkeypatch, on: bool):
    m = AsyncMock(return_value=on)
    monkeypatch.setattr(wallet, "ledger_reads_enabled", m)
    monkeypatch.setattr(quota_service, "ledger_reads_enabled", m)


async def gate(db, run_id, **kw):
    return await quota_service.authorize_workflow_run_start(
        workflow_id=10, organization_id=db.org_id, workflow_run_id=run_id, **kw
    )


def rid() -> int:
    return random.randint(1, 2_000_000_000)


async def test_flag_off_uses_old_path_and_never_touches_ledger(db, monkeypatch):
    flag(monkeypatch, False)
    r = await gate(db, rid())
    assert not r.has_quota and r.error_code == "plan_required"
    assert db.legacy_called
    assert (await db.get_billing_state(db.org_id))["held"] == 0
    # Old settle path: deduct_usage only for orgs that bought a plan.
    db.legacy_wallet = {"minutes_remaining": 5, "has_purchased": True}
    db.run_seconds = 60
    await wallet.deduct_completed_run(rid())
    assert db.deducted
    assert (await db.get_billing_state(db.org_id))["minutes_remaining"] == 0


async def test_flag_on_reserves_at_start_and_settles_at_end(db, monkeypatch):
    flag(monkeypatch, True)
    await db.grant_minutes(db.org_id, 10, "pack", f"g:{db.org_id}", FUTURE)
    run = rid()
    assert (await gate(db, run)).has_quota
    assert (await db.get_billing_state(db.org_id))["available"] == 5  # 5-min hold
    assert not db.legacy_called
    # Gate called again for the same run: same hold.
    assert (await gate(db, run)).has_quota
    assert (await db.get_billing_state(db.org_id))["available"] == 5

    db.run_seconds = 90
    await wallet.deduct_completed_run(run)
    st = await db.get_billing_state(db.org_id)
    assert st["held"] == 0 and float(st["minutes_remaining"]) == pytest.approx(8.5)
    await wallet.deduct_completed_run(run)  # replay is a no-op
    st = await db.get_billing_state(db.org_id)
    assert float(st["minutes_remaining"]) == pytest.approx(8.5)
    assert not db.deducted


async def test_flag_on_zero_length_call_releases_hold(db, monkeypatch):
    flag(monkeypatch, True)
    await db.grant_minutes(db.org_id, 10, "pack", f"g:{db.org_id}", FUTURE)
    run = rid()
    await gate(db, run)
    db.run_seconds = 0
    await wallet.deduct_completed_run(run)
    st = await db.get_billing_state(db.org_id)
    assert st["held"] == 0 and st["minutes_remaining"] == 10


async def test_flag_on_refusal_codes(db, monkeypatch):
    flag(monkeypatch, True)
    r = await gate(db, rid())  # never had anything
    assert (r.has_quota, r.error_code) == (False, "plan_required")
    await db.grant_minutes(db.org_id, 1, "trial", f"t:{db.org_id}", FUTURE)
    run = rid()
    assert (await gate(db, run)).has_quota
    db.run_seconds = 120  # uses the whole trial (overage forgiven)
    await wallet.deduct_completed_run(run)
    r = await gate(db, rid())
    assert r.error_code == "trial_expired"
    await db.grant_minutes(db.org_id, 1, "pack", f"p:{db.org_id}", FUTURE)
    run = rid()
    await gate(db, run)
    db.run_seconds = 120
    await wallet.deduct_completed_run(run)
    r = await gate(db, rid())
    assert r.error_code == "minutes_exhausted"
    assert r.error_message == wallet.PLAN_MINUTES_EXHAUSTED_MESSAGE


async def test_flag_on_two_starts_on_last_minute_one_refused(db, monkeypatch):
    flag(monkeypatch, True)
    await db.grant_minutes(db.org_id, 3, "pack", f"g:{db.org_id}", FUTURE)
    # Each hold is min(available, 5) = the whole balance, so only one fits.
    a, b = await asyncio.gather(gate(db, rid()), gate(db, rid()))
    assert sorted([a.has_quota, b.has_quota]) == [False, True]


async def test_refusal_after_reserve_releases_hold(db, monkeypatch):
    flag(monkeypatch, True)
    await db.grant_minutes(db.org_id, 10, "pack", f"g:{db.org_id}", FUTURE)

    async def no_run(*a, **k):
        return None

    monkeypatch.setattr(db, "get_workflow_run", no_run)  # fails after the hold
    r = await gate(db, rid())
    assert r.error_code == "workflow_run_not_found"
    assert (await db.get_billing_state(db.org_id))["held"] == 0


async def test_text_chat_checks_but_never_holds(db, monkeypatch):
    flag(monkeypatch, True)
    r = await gate(db, rid(), reserve=False)
    assert r.error_code == "plan_required"
    await db.grant_minutes(db.org_id, 10, "pack", f"g:{db.org_id}", FUTURE)
    assert (await gate(db, rid(), reserve=False)).has_quota
    assert (await db.get_billing_state(db.org_id))["held"] == 0


async def test_fail_closed_on_ledger_error(db, monkeypatch):
    flag(monkeypatch, True)
    monkeypatch.setattr(
        db, "reserve_minutes", AsyncMock(side_effect=RuntimeError("db down"))
    )
    r = await gate(db, rid())
    assert (r.has_quota, r.error_code) == (False, "quota_check_failed")
    assert not db.legacy_called  # no fall back to the old, fail-open path


# ---- campaign: pause instead of failing contacts ----


def _dispatcher_env(monkeypatch, error_code):
    fake_db = AsyncMock()
    fake_db.get_workflow.return_value = SimpleNamespace(id=10)
    fake_db.create_workflow_run.return_value = SimpleNamespace(id=77)
    fake_db.get_campaign_by_id.return_value = SimpleNamespace(
        id=5,
        workflow_id=10,
        organization_id=1,
        telephony_configuration_id=1,
        state="running",
        rate_limit_per_second=1,
        created_by=1,
        orchestrator_metadata=None,
    )
    fake_db.claim_queued_runs_for_processing.return_value = [
        SimpleNamespace(
            id=i,
            context_variables={"phone_number": "+1"},
            source_uuid="s",
        )
        for i in (1, 2)
    ]
    monkeypatch.setattr(dispatcher_mod, "db_client", fake_db)
    monkeypatch.setattr(
        dispatcher_mod,
        "prepare_workflow_run_inputs",
        AsyncMock(return_value=SimpleNamespace(definition_id=1)),
    )
    monkeypatch.setattr(dispatcher_mod, "rate_limiter", AsyncMock())
    monkeypatch.setattr(dispatcher_mod, "call_concurrency", AsyncMock())
    monkeypatch.setattr(
        dispatcher_mod,
        "authorize_workflow_run_start",
        AsyncMock(
            return_value=quota_service.QuotaCheckResult(
                has_quota=False, error_code=error_code, error_message="no minutes"
            )
        ),
    )
    release = AsyncMock()
    monkeypatch.setattr(dispatcher_mod, "release_run_reservation", release)
    d = CampaignCallDispatcher()
    d.get_provider_for_campaign = AsyncMock(
        return_value=SimpleNamespace(from_numbers=[], PROVIDER_NAME="x")
    )
    d.acquire_concurrent_slot = AsyncMock(
        return_value=SimpleNamespace(slot_id="x", scope_key=None)
    )
    return d, fake_db, release


async def test_campaign_no_minutes_pauses_without_failing_contacts(monkeypatch):
    d, fake_db, release = _dispatcher_env(monkeypatch, "minutes_exhausted")

    assert await d.process_batch(5) == 0

    states = [c.kwargs.get("state") for c in fake_db.update_queued_run.await_args_list]
    assert "failed" not in states
    assert fake_db.update_campaign.await_args.kwargs == {
        "campaign_id": 5,
        "state": "paused",
    }
    assert fake_db.append_campaign_log.await_args.kwargs["event"] == "billing_paused"
    release.assert_awaited()  # held minutes given back


async def test_campaign_non_billing_refusal_still_fails_contact(monkeypatch):
    d, fake_db, _ = _dispatcher_env(monkeypatch, "workflow_not_found")
    await d.process_batch(5)
    fake_db.update_campaign.assert_not_awaited()
    assert fake_db.update_queued_run.await_args_list[-1].kwargs["state"] == "failed"
