"""Trial grant, abuse checks, config changes and the housekeeping cron (slice 7)."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from api.db.db_client import DBClient
from api.db.models import OrganizationModel
from api.db.platform_client import PlatformClient
from api.services.billing import trial
from api.tasks import billing_housekeeping as hk


@pytest.fixture
async def clients(test_engine, monkeypatch):
    # Fresh clients per test: pooled connections must not cross event loops.
    db, plat = DBClient(), PlatformClient()
    monkeypatch.setattr(trial, "db_client", db)
    monkeypatch.setattr(trial, "platform_client", plat)
    monkeypatch.setattr(hk, "db_client", db)
    await plat.upsert_platform_config(
        trial.TRIAL_KEY,
        {"enabled": True, "days": 14, "minutes": 30, "max_per_ip_per_day": 3,
         "blocked_email_domains": ["mailinator.com"]},
    )
    yield db, plat
    await db.engine.dispose()
    await plat.engine.dispose()


async def _org(db) -> int:
    async with db.async_session() as s:
        org = OrganizationModel(provider_id=f"trial-org-{uuid.uuid4().hex}")
        s.add(org)
        await s.flush()
        oid = org.id
        await s.commit()
        return oid


def _email() -> str:
    return f"{uuid.uuid4().hex[:12]}@example.com"


async def test_trial_granted_once(clients):
    db, _ = clients
    org, email = await _org(db), _email()
    assert (await trial.start_trial(org, email))["granted"]
    assert (await trial.start_trial(org, email))["granted"]  # replay
    state = await db.get_billing_state(org)
    assert state["status"] == "trialing" and state["minutes_remaining"] == 30
    acct = await db.get_billing_account(org)
    assert acct.status == "trialing" and acct.trial_ends_at is not None


async def test_same_email_hash_gets_no_trial(clients):
    db, _ = clients
    email = f"{uuid.uuid4().hex[:10]}@gmail.com"
    first, second = await _org(db), await _org(db)
    assert (await trial.start_trial(first, email))["granted"]
    # +tag and dots normalise to the same person
    alias = email.replace("@", "+x@")
    alias = alias[0] + "." + alias[1:]
    res = await trial.start_trial(second, alias)
    assert res == {"granted": False, "reason": "email_used"}
    state = await db.get_billing_state(second)
    assert state["status"] == "read_only" and state["minutes_remaining"] == 0
    acct = await db.get_billing_account(second)
    assert acct.trial_denied_reason == "email_used"


async def test_device_ip_and_domain_denied(clients):
    db, _ = clients
    tok = uuid.uuid4().hex
    assert (await trial.start_trial(await _org(db), _email(), device_token=tok))["granted"]
    r = await trial.start_trial(await _org(db), _email(), device_token=tok)
    assert r["reason"] == "device_used"
    r = await trial.start_trial(await _org(db), "a@mailinator.com")
    assert r["reason"] == "disposable_domain"
    ip = f"10.{uuid.uuid4().int % 250}.{uuid.uuid4().int % 250}.7"
    results = [(await trial.start_trial(await _org(db), _email(), ip=ip))["granted"] for _ in range(4)]
    assert results == [True, True, True, False]


async def test_days_cap_ends_trial(clients):
    db, _ = clients
    org = await _org(db)
    await trial.start_trial(org, _email())
    async with db.async_session() as s:
        await s.execute(
            text("update ledger_grants set expires_at = now() - interval '1 minute' "
                 "where organization_id = :o"), {"o": org})
        await s.commit()
    assert (await db.get_billing_state(org))["status"] == "read_only"


async def test_minutes_cap_ends_trial(clients):
    db, _ = clients
    org = await _org(db)
    await trial.start_trial(org, _email())
    async with db.async_session() as s:
        await s.execute(
            text("update ledger_grants set remaining = 0 where organization_id = :o"), {"o": org})
        await s.commit()
    assert (await db.get_billing_state(org))["status"] == "read_only"


async def test_config_change_applies_to_next_signup_only(clients):
    db, plat = clients
    a, b = await _org(db), await _org(db)
    await trial.start_trial(a, _email())
    await plat.upsert_platform_config(
        trial.TRIAL_KEY, {"enabled": True, "days": 3, "minutes": 5, "max_per_ip_per_day": 3})
    await trial.start_trial(b, _email())
    assert (await db.get_billing_state(a))["minutes_remaining"] == 30
    assert (await db.get_billing_state(b))["minutes_remaining"] == 5
    g = await db.get_trial_grant(b)
    assert g.days == 3
    assert abs((await db.get_billing_account(b)).trial_ends_at - g.granted_at - timedelta(days=3)) < timedelta(seconds=1)


async def test_expiry_cron_expires_lot_and_syncs_status(clients):
    db, _ = clients
    org = await _org(db)
    await trial.start_trial(org, _email())
    async with db.async_session() as s:
        await s.execute(
            text("update ledger_grants set expires_at = now() - interval '1 minute' "
                 "where organization_id = :o"), {"o": org})
        await s.commit()
    assert (await db.get_billing_account(org)).status == "trialing"  # stale cache
    out = await hk.billing_housekeeping({})
    assert out["expired"] >= 1 and out["status_changed"] >= 1
    assert (await db.get_billing_account(org)).status == "read_only"
    async with db.async_session() as s:
        rem = (await s.execute(
            text("select remaining from ledger_grants where organization_id = :o"), {"o": org})).scalar()
    assert rem == 0
