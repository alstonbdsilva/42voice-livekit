"""Review fixes: reservation reuse, free embed chat, settle early-return release, legacy checkout."""

import random
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from api.db.billing_ledger_client import BillingLedgerClient
from api.db.models import OrganizationModel
from api.routes import plans as plans_routes
from api.services import quota_service
from api.services.auth.depends import get_user
from api.services.plans import wallet
from api.services.workflow import embed_session_service

FUTURE = datetime.now(UTC) + timedelta(days=30)


class Facade(BillingLedgerClient):
    org_id = 0
    mode = "twilio"
    superuser = False
    run_seconds = 60

    async def get_workflow_run_by_id(self, run_id):
        return SimpleNamespace(
            mode=self.mode,
            usage_info={"call_duration_seconds": self.run_seconds},
            workflow=SimpleNamespace(
                organization_id=self.org_id, user=SimpleNamespace(is_superuser=self.superuser)
            ),
        )

    async def get_workflow(self, workflow_id, organization_id=None):
        return SimpleNamespace(
            id=workflow_id, user_id=1, workflow_configurations={"max_call_duration": 300}
        )

    async def get_user_by_id(self, uid):
        return SimpleNamespace(id=uid, is_superuser=False)

    async def is_user_member_of_organization(self, user_id, organization_id):
        return True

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
    on = AsyncMock(return_value=True)
    monkeypatch.setattr(wallet, "ledger_reads_enabled", on)
    monkeypatch.setattr(quota_service, "ledger_reads_enabled", on)
    async with client.async_session() as s:
        org = OrganizationModel(provider_id=f"fx-org-{uuid.uuid4().hex}")
        s.add(org)
        await s.flush()
        client.org_id = org.id
        await s.commit()
    yield client
    await client.engine.dispose()


def rid() -> int:
    return random.randint(1, 2_000_000_000)


async def test_reserve_after_settle_is_refused(db):
    await db.grant_minutes(db.org_id, 10, "pack", f"g:{db.org_id}", FUTURE)
    run = rid()
    assert (await db.reserve_minutes(db.org_id, run))["ok"]
    await db.settle_usage(db.org_id, run, 1)
    res = await db.reserve_minutes(db.org_id, run)
    assert not res["ok"] and res["reason"] == "run_already_settled"
    assert (await db.get_billing_state(db.org_id))["held"] == 0


async def test_released_run_rechecks_balance_and_reholds(db):
    await db.grant_minutes(db.org_id, 10, "pack", f"g:{db.org_id}", FUTURE)
    run = rid()
    assert (await db.reserve_minutes(db.org_id, run))["ok"]
    await db.release_reservation(db.org_id, run)
    assert (await db.get_billing_state(db.org_id))["held"] == 0
    assert (await db.reserve_minutes(db.org_id, run))["ok"]
    assert (await db.get_billing_state(db.org_id))["held"] == 5
    # Released again, then the balance is gone: the re-check refuses.
    await db.release_reservation(db.org_id, run)
    other = rid()
    await db.settle_usage(db.org_id, other, 10)
    res = await db.reserve_minutes(db.org_id, run)
    assert not res["ok"] and res["reason"] == "minutes_exhausted"


async def test_embed_chat_creates_no_hold(db, monkeypatch):
    monkeypatch.setattr(embed_session_service, "db_client", db)
    await db.grant_minutes(db.org_id, 10, "pack", f"g:{db.org_id}", FUTURE)
    token = SimpleNamespace(created_by=1, workflow_id=10, organization_id=db.org_id)
    res = await embed_session_service.authorize_embed_workflow_run_start(
        embed_token=token, workflow_run_id=rid()
    )
    assert res.has_quota
    assert (await db.get_billing_state(db.org_id))["held"] == 0


async def test_superadmin_owner_settle_releases_hold(db):
    await db.grant_minutes(db.org_id, 10, "pack", f"g:{db.org_id}", FUTURE)
    run = rid()
    assert (await db.reserve_minutes(db.org_id, run))["ok"]
    db.superuser = True
    await wallet.deduct_completed_run(run)
    st = await db.get_billing_state(db.org_id)
    assert st["held"] == 0 and float(st["minutes_remaining"]) == 10


async def test_textchat_settle_charges_elapsed_minutes_and_releases_hold(db):
    await db.grant_minutes(db.org_id, 10, "pack", f"g:{db.org_id}", FUTURE)
    run = rid()
    assert (await db.reserve_minutes(db.org_id, run))["ok"]
    db.mode = "textchat"
    db.run_seconds = 150
    await wallet.deduct_completed_run(run)
    st = await db.get_billing_state(db.org_id)
    assert st["held"] == 0 and float(st["minutes_remaining"]) == 7.5


async def test_legacy_checkout_confirm_410_and_webhook_ignored_when_flag_on():
    app = FastAPI()
    app.include_router(plans_routes.router, prefix="/api/v1")
    app.dependency_overrides[get_user] = lambda: SimpleNamespace(
        id=1, selected_organization_id=5, role="admin", is_superuser=False, email="a@b.c"
    )
    with patch.object(plans_routes, "ledger_reads_enabled", AsyncMock(return_value=True)):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as http:
            for url, body in (
                ("/api/v1/plans/2/checkout", None),
                ("/api/v1/plans/confirm", {"session_id": "cs_1"}),
            ):
                res = await http.post(url, json=body)
                assert res.status_code == 410, url
                assert res.json()["detail"]["code"] == "legacy_checkout_disabled"
            res = await http.post("/api/v1/plans/stripe/webhook", content=b"{}")
            assert res.status_code == 200
