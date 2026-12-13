"""Ledger core (billing slice 2), against a real Postgres.

These tests commit for real (concurrency needs separate connections), so each
test uses a fresh org. Ledger rows are append-only, so orgs are left behind.
"""

import asyncio
import random
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text

from api.db.billing_ledger_client import BillingLedgerClient
from api.db.models import OrganizationModel

D = Decimal
FUTURE = datetime.now(UTC) + timedelta(days=30)


@pytest.fixture
async def db_client(test_engine):  # test_engine: creates + migrates the test DB
    # Own engine per test: pooled connections must not cross event loops.
    client = BillingLedgerClient()
    yield client
    await client.engine.dispose()


@pytest.fixture
async def org_id(db_client):
    async with db_client.async_session() as s:
        org = OrganizationModel(provider_id=f"ledger-org-{uuid.uuid4().hex}")
        s.add(org)
        await s.flush()
        oid = org.id
        await s.commit()
        return oid


def _run_id() -> int:
    return random.randint(1, 2_000_000_000)


async def _available(db_client, org_id) -> Decimal:
    return (await db_client.get_billing_state(org_id))["available"]


async def _assert_invariants(db_client, org_id):
    rows = await db_client.execute_raw_query(
        """
        SELECT g.id, g.remaining,
               COALESCE((SELECT SUM(e.amount) FROM ledger_entries e
                         WHERE e.grant_id = g.id AND e.account = 'wallet'), 0) AS wallet
        FROM ledger_grants g WHERE g.organization_id = :org
        """,
        {"org": org_id},
    )
    for r in rows:  # invariant B
        assert r["wallet"] == r["remaining"], r
        assert r["remaining"] >= 0
    unbalanced = await db_client.execute_raw_query(
        """
        SELECT e.txn_id FROM ledger_entries e WHERE e.organization_id = :org
        GROUP BY e.txn_id, e.unit HAVING SUM(e.amount) <> 0
        """,
        {"org": org_id},
    )
    assert unbalanced == []  # invariant A
    live = await db_client.execute_raw_query(
        """
        SELECT COALESCE(SUM(remaining), 0) AS s FROM ledger_grants
        WHERE organization_id = :org AND revoked_at IS NULL
          AND (expires_at IS NULL OR expires_at > now())
        """,
        {"org": org_id},
    )
    state = await db_client.get_billing_state(org_id)
    assert state["minutes_remaining"] == live[0]["s"]  # invariant C


async def test_grant_then_balance(db_client, org_id):
    assert (await db_client.get_billing_state(org_id))["status"] == "read_only"
    r = await db_client.grant_minutes(org_id, 30, "pack", f"grant:test:{org_id}", FUTURE)
    assert r["applied"] and r["grant_id"]
    state = await db_client.get_billing_state(org_id)
    assert state["available"] == D("30.000")
    assert state["status"] == "active" and state["has_paid"]
    page = await db_client.list_ledger_entries(org_id)
    assert [e["minutes_delta"] for e in page["entries"]] == [D("30.000")]
    assert page["entries"][0]["kind"] == "grant"
    await _assert_invariants(db_client, org_id)


async def test_reserve_settle_less_releases_remainder(db_client, org_id):
    await db_client.grant_minutes(org_id, 10, "pack", f"grant:test:{org_id}", FUTURE)
    run = _run_id()
    res = await db_client.reserve_minutes(org_id, run, hold_minutes=5)
    assert res["ok"] and res["minutes"] == D("5.000")
    assert await _available(db_client, org_id) == D("5.000")
    # Gate called twice for the same run: same reservation back.
    again = await db_client.reserve_minutes(org_id, run, hold_minutes=5)
    assert again["reservation_id"] == res["reservation_id"]
    assert await _available(db_client, org_id) == D("5.000")

    s = await db_client.settle_usage(org_id, run, D("2.5"))
    assert s["applied"] and s["consumed"] == D("2.500") and s["overage_minutes"] == 0
    # The hold is gone; only the 2.5 used is gone from the balance.
    assert await _available(db_client, org_id) == D("7.500")
    rows = await db_client.execute_raw_query(
        "SELECT status FROM usage_reservations WHERE workflow_run_id = :r", {"r": run}
    )
    assert rows[0]["status"] == "settled"
    await _assert_invariants(db_client, org_id)


async def test_release_frees_hold(db_client, org_id):
    await db_client.grant_minutes(org_id, 10, "pack", f"grant:test:{org_id}", FUTURE)
    run = _run_id()
    await db_client.reserve_minutes(org_id, run, hold_minutes=4)
    assert await _available(db_client, org_id) == D("6.000")
    assert await db_client.release_reservation(org_id, run) is True
    assert await _available(db_client, org_id) == D("10.000")
    assert await db_client.release_reservation(org_id, run) is False


async def test_reserve_refused_without_balance(db_client, org_id):
    r = await db_client.reserve_minutes(org_id, _run_id())
    assert not r["ok"] and r["reason"] == "plan_required"
    await db_client.grant_minutes(org_id, 2, "pack", f"grant:test:{org_id}", FUTURE)
    first = await db_client.reserve_minutes(org_id, _run_id(), hold_minutes=5)
    assert first["ok"] and first["minutes"] == D("2.000")  # capped at available
    second = await db_client.reserve_minutes(org_id, _run_id(), hold_minutes=5)
    assert not second["ok"] and second["reason"] == "minutes_exhausted"
    # Check-only (no run id) holds nothing.
    assert (await db_client.reserve_minutes(org_id, None))["ok"] is False


async def test_trial_expired_reason(db_client, org_id):
    past = datetime.now(UTC) - timedelta(minutes=1)
    await db_client.grant_minutes(org_id, 30, "trial", f"grant:trial:{org_id}", past)
    r = await db_client.reserve_minutes(org_id, _run_id())
    assert r["reason"] == "trial_expired"
    assert (await db_client.get_billing_state(org_id))["status"] == "read_only"


async def test_concurrent_reserves_cannot_overdraw(db_client, org_id):
    await db_client.grant_minutes(org_id, 5, "pack", f"grant:test:{org_id}", FUTURE)
    results = await asyncio.gather(
        *[db_client.reserve_minutes(org_id, _run_id(), hold_minutes=5) for _ in range(20)]
    )
    assert sum(r["ok"] for r in results) == 1
    assert await _available(db_client, org_id) == 0


async def test_concurrent_reserves_split_last_minutes(db_client, org_id):
    await db_client.grant_minutes(org_id, 3, "pack", f"grant:test:{org_id}", FUTURE)
    results = await asyncio.gather(
        *[db_client.reserve_minutes(org_id, _run_id(), hold_minutes=2) for _ in range(2)]
    )
    assert all(r["ok"] for r in results)
    assert sorted(r["minutes"] for r in results) == [D("1.000"), D("2.000")]
    assert await _available(db_client, org_id) == 0


async def test_idempotent_replay(db_client, org_id):
    key = f"grant:test:{org_id}"
    a = await db_client.grant_minutes(org_id, 10, "pack", key, FUTURE)
    b = await db_client.grant_minutes(org_id, 10, "pack", key, FUTURE)
    assert a["applied"] and not b["applied"]
    assert (a["txn_id"], a["grant_id"]) == (b["txn_id"], b["grant_id"])
    assert await _available(db_client, org_id) == D("10.000")

    run = _run_id()
    await db_client.reserve_minutes(org_id, run)
    s1, s2 = await asyncio.gather(
        db_client.settle_usage(org_id, run, 3), db_client.settle_usage(org_id, run, 3)
    )
    assert sorted([s1["applied"], s2["applied"]]) == [False, True]
    assert s1["txn_id"] == s2["txn_id"]
    assert s1["consumed"] == s2["consumed"] == D("3.000")
    assert await _available(db_client, org_id) == D("7.000")
    await _assert_invariants(db_client, org_id)


async def test_idempotency_key_of_other_org_rejected(db_client, org_id):
    async with db_client.async_session() as s:
        other = OrganizationModel(provider_id=f"ledger-org-{uuid.uuid4().hex}")
        s.add(other)
        await s.flush()
        other_id = other.id
        await s.commit()
    key = f"grant:test:{org_id}"
    await db_client.grant_minutes(org_id, 1, "pack", key, FUTURE)
    with pytest.raises(ValueError):
        await db_client.grant_minutes(other_id, 1, "pack", key, FUTURE)


async def test_expired_lot_ignored_then_zeroed(db_client, org_id):
    past = datetime.now(UTC) - timedelta(seconds=1)
    g = await db_client.grant_minutes(org_id, 8, "pack", f"grant:old:{org_id}", past)
    await db_client.grant_minutes(org_id, 2, "pack", f"grant:new:{org_id}", FUTURE)
    # Before the cron: the expired lot does not count.
    assert await _available(db_client, org_id) == D("2.000")
    assert await db_client.post_expiries() >= 1
    rows = await db_client.execute_raw_query(
        "SELECT remaining FROM ledger_grants WHERE id = :g", {"g": g["grant_id"]}
    )
    assert rows[0]["remaining"] == 0
    kinds = [e["kind"] for e in (await db_client.list_ledger_entries(org_id))["entries"]]
    assert kinds.count("expiry") == 1
    assert await _available(db_client, org_id) == D("2.000")
    # Re-running the cron changes nothing for this org.
    await db_client.post_expiries()
    kinds = [e["kind"] for e in (await db_client.list_ledger_entries(org_id))["entries"]]
    assert kinds.count("expiry") == 1
    await _assert_invariants(db_client, org_id)


async def test_consumes_earliest_expiry_first_and_overage(db_client, org_id):
    soon = datetime.now(UTC) + timedelta(days=1)
    late = await db_client.grant_minutes(org_id, 5, "pack", f"grant:late:{org_id}", FUTURE)
    early = await db_client.grant_minutes(org_id, 3, "trial", f"grant:early:{org_id}", soon)
    run = _run_id()
    await db_client.reserve_minutes(org_id, run, hold_minutes=5)
    s = await db_client.settle_usage(org_id, run, 4)
    assert s["consumed"] == D("4.000")
    rem = {
        r["id"]: r["remaining"]
        for r in await db_client.execute_raw_query(
            "SELECT id, remaining FROM ledger_grants WHERE organization_id = :o",
            {"o": org_id},
        )
    }
    assert rem[early["grant_id"]] == 0 and rem[late["grant_id"]] == D("4.000")

    # A call longer than the balance: take what is left, forgive the rest.
    run2 = _run_id()
    await db_client.reserve_minutes(org_id, run2, hold_minutes=5)
    s2 = await db_client.settle_usage(org_id, run2, 9)
    assert s2["consumed"] == D("4.000") and s2["overage_minutes"] == D("5.000")
    state = await db_client.get_billing_state(org_id)
    assert state["available"] == 0 and state["minutes_remaining"] == 0
    await _assert_invariants(db_client, org_id)


async def test_randomized_sequence_keeps_invariants(db_client, org_id):
    rng = random.Random(42)
    runs: list[int] = []
    for i in range(60):
        op = rng.choice(["grant", "reserve", "settle", "release", "expire"])
        if op == "grant":
            exp = datetime.now(UTC) + timedelta(days=rng.choice([-1, 1, 30]))
            await db_client.grant_minutes(
                org_id, rng.randint(1, 10), "pack", f"grant:rand:{org_id}:{i}", exp
            )
        elif op == "reserve":
            run = _run_id()
            if (await db_client.reserve_minutes(org_id, run, rng.randint(1, 20)))["ok"]:
                runs.append(run)
        elif op == "settle" and runs:
            await db_client.settle_usage(org_id, runs.pop(), D(rng.randint(0, 900)) / 60)
        elif op == "release" and runs:
            await db_client.release_reservation(org_id, runs.pop())
        elif op == "expire":
            await db_client.post_expiries()
        state = await db_client.get_billing_state(org_id)
        assert state["available"] >= 0
    await _assert_invariants(db_client, org_id)


async def test_ledger_rows_are_append_only(db_client, org_id):
    await db_client.grant_minutes(org_id, 1, "pack", f"grant:test:{org_id}", FUTURE)
    async with db_client.async_session() as s:
        with pytest.raises(Exception):
            await s.execute(
                text("UPDATE ledger_entries SET amount = 0 WHERE organization_id = :o"),
                {"o": org_id},
            )
