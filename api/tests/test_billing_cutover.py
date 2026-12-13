"""Billing slice 4: zero-start cutover, flags, ledger sanity checks (real Postgres)."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text

from api.db.billing_cutover_client import LEGACY_STATUS, BillingCutoverClient
from api.db.billing_ledger_client import BillingLedgerClient
from api.db.plan_client import PlanClient
from api.db.models import OrganizationModel, PlanPurchaseModel
from api.services.billing import flags as flags_mod


class _Client(BillingCutoverClient, BillingLedgerClient, PlanClient):
    pass


@pytest.fixture
async def db_client(test_engine):
    client = _Client()
    yield client
    await client.engine.dispose()


async def _org(db_client) -> int:
    async with db_client.async_session() as s:
        org = OrganizationModel(provider_id=f"cutover-{uuid.uuid4().hex}")
        s.add(org)
        await s.flush()
        oid = org.id
        await s.commit()
        return oid


async def _purchase(db_client, org_id, status="paid") -> int:
    async with db_client.async_session() as s:
        p = PlanPurchaseModel(
            organization_id=org_id, plan_name="Sandbox", minutes=100,
            minutes_remaining=40, price_usd_cents=1000, status=status,
            expires_at=datetime.now(UTC) + timedelta(days=5),
        )
        s.add(p)
        await s.flush()
        pid = p.id
        await s.commit()
        return pid


async def _scalar(db_client, sql, **p):
    async with db_client.async_session() as s:
        return (await s.execute(text(sql), p)).scalar_one()


async def test_cutover_marks_legacy_creates_accounts_and_is_idempotent(db_client):
    org = await _org(db_client)
    paid = await _purchase(db_client, org)
    pending = await _purchase(db_client, org, status="pending")

    first = await db_client.start_ledger_at_zero()
    assert first["purchases_marked_legacy"] >= 1
    assert await _scalar(db_client, "SELECT status FROM plan_purchases WHERE id=:i", i=paid) == LEGACY_STATUS
    assert await _scalar(db_client, "SELECT status FROM plan_purchases WHERE id=:i", i=pending) == "pending"
    # row kept, balance untouched in the old table, nothing granted in the ledger
    assert await _scalar(db_client, "SELECT minutes_remaining FROM plan_purchases WHERE id=:i", i=paid) == Decimal("40")
    assert await _scalar(db_client, "SELECT ledger_since IS NOT NULL FROM billing_accounts WHERE organization_id=:o", o=org)
    assert (await db_client.get_billing_state(org))["available"] == 0
    assert await _scalar(db_client, "SELECT COUNT(*) FROM ledger_grants WHERE organization_id=:o", o=org) == 0
    # old wallet no longer sees it
    assert (await db_client.get_wallet(org))["minutes_remaining"] == 0

    since = await _scalar(db_client, "SELECT ledger_since FROM billing_accounts WHERE organization_id=:o", o=org)
    again = await db_client.start_ledger_at_zero()
    assert again == {"accounts_stamped": 0, "purchases_marked_legacy": 0}
    assert await _scalar(db_client, "SELECT ledger_since FROM billing_accounts WHERE organization_id=:o", o=org) == since


async def test_invariants_clean_after_normal_ledger_use_and_c_drift(db_client):
    org = await _org(db_client)
    await db_client.grant_minutes(
        org, minutes=Decimal("10"), source="pack", idempotency_key=f"t:{uuid.uuid4().hex}",
        expires_at=datetime.now(UTC) + timedelta(days=30),
    )
    res = await db_client.check_ledger_invariants()
    assert res["B"] == [] and res["C"] == []

    # break C by hand: a lot whose cache disagrees with its entries
    async with db_client.async_session() as s:
        await s.execute(text("UPDATE ledger_grants SET remaining = remaining - 1 WHERE organization_id=:o"), {"o": org})
        await s.commit()
    bad = await db_client.check_ledger_invariants()
    assert len(bad["C"]) == 1


async def test_stuck_hold_flagged_by_check_e(db_client):
    org = await _org(db_client)
    await db_client.grant_minutes(
        org, minutes=Decimal("10"), source="pack", idempotency_key=f"t:{uuid.uuid4().hex}",
        expires_at=datetime.now(UTC) + timedelta(days=30),
    )
    await db_client.reserve_minutes(org, workflow_run_id=987000 + org)
    assert (await db_client.check_ledger_invariants())["E"] == []
    future = datetime.now(UTC) + timedelta(days=1)
    assert len((await db_client.check_ledger_invariants(now=future))["E"]) >= 1


async def test_flags_default_off_cache_and_failure(monkeypatch):
    flags_mod.invalidate_flags_cache()
    calls = []

    class FakeDB:
        value = None
        fail = False

        async def get_platform_config_value(self, key):
            calls.append(key)
            if self.fail:
                raise RuntimeError("db down")
            return self.value

    fake = FakeDB()
    import api.db.platform_client as platform_client_mod
    monkeypatch.setattr(platform_client_mod, "platform_client", fake)

    assert await flags_mod.get_billing_flags() == {"ledger_reads": False, "read_only_enforced": False}
    fake.value = {"ledger_reads": True}
    assert await flags_mod.ledger_reads_enabled() is False  # still cached
    assert len(calls) == 1
    flags_mod.invalidate_flags_cache()
    assert await flags_mod.ledger_reads_enabled() is True
    assert await flags_mod.read_only_enforced() is False

    # read failure after cache expiry keeps the last value; with no cache, defaults (off)
    flags_mod._cache = (flags_mod._cache[0] - 100, flags_mod._cache[1])
    fake.fail = True
    assert await flags_mod.ledger_reads_enabled() is True
    flags_mod.invalidate_flags_cache()
    assert await flags_mod.ledger_reads_enabled() is False
    flags_mod.invalidate_flags_cache()


async def test_reconcile_task_registered_and_runs(db_client, monkeypatch):
    from api.tasks import billing_reconcile
    import api.tasks.billing_reconcile as mod

    monkeypatch.setattr(mod, "db_client", db_client)
    assert billing_reconcile.reconcile_billing in billing_reconcile.FUNCTIONS
    assert len(billing_reconcile.CRON_JOBS) == 1
    result = await billing_reconcile.reconcile_billing({})
    assert set(result) == {"B", "C", "D", "E"}
