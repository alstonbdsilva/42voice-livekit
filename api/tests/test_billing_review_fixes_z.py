"""Review fixes: ledger purge on account deletion, webhook payload retention."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from api.db.db_client import DBClient
from api.db.models import OrganizationModel, UserModel


@pytest.fixture
async def db(test_engine):
    client = DBClient()
    yield client
    await client.engine.dispose()


async def _org(db) -> int:
    async with db.async_session() as s:
        org = OrganizationModel(provider_id=f"fix-org-{uuid.uuid4().hex}")
        s.add(org)
        await s.flush()
        oid = org.id
        await s.commit()
        return oid


async def _count(db, sql, **p) -> int:
    async with db.async_session() as s:
        return (await s.execute(text(sql), p)).scalar()


async def _org_with_ledger(db) -> int:
    org = await _org(db)
    future = datetime.now(UTC) + timedelta(days=5)
    await db.grant_minutes(org, 30, "trial", f"grant:fix:{org}", future)
    run = abs(hash(uuid.uuid4())) % 2_000_000_000
    await db.reserve_minutes(org, run)
    await db.settle_usage(org, run, 2)
    assert await _count(db, "select count(*) from ledger_entries where organization_id=:o", o=org) > 2
    return org


async def test_org_deletion_with_ledger_rows(db):
    org = await _org_with_ledger(db)
    admin = await _org(db)  # any int id is fine as reassign target only if users exist
    async with db.async_session() as s:
        u = UserModel(provider_id=f"fix-admin-{uuid.uuid4().hex}")
        s.add(u)
        await s.flush()
        uid = u.id
        await s.commit()
    await db.delete_organization_account(org, uid)
    for t in ("ledger_entries", "ledger_transactions", "ledger_grants"):
        assert await _count(db, f"select count(*) from {t} where organization_id=:o", o=org) == 0
    assert await _count(db, "select count(*) from organizations where id=:o", o=org) == 0


async def test_user_deletion_nulls_actor(db):
    org = await _org(db)
    async with db.async_session() as s:
        u = UserModel(provider_id=f"fix-actor-{uuid.uuid4().hex}")
        r = UserModel(provider_id=f"fix-reassign-{uuid.uuid4().hex}")
        s.add_all([u, r])
        await s.flush()
        uid, rid = u.id, r.id
        await s.commit()
    await db.grant_minutes(org, 5, "admin", f"grant:fix:{org}", None, actor_user_id=uid)
    await db.delete_user_account(uid, rid)
    assert await _count(
        db, "select count(*) from ledger_transactions where organization_id=:o and actor_user_id is not null", o=org
    ) == 0
    assert await _count(db, "select count(*) from ledger_transactions where organization_id=:o", o=org) >= 1


async def test_plain_mutation_still_rejected(db):
    org = await _org_with_ledger(db)
    for sql in (
        "update ledger_transactions set memo='x' where organization_id=:o",
        "delete from ledger_entries where organization_id=:o",
    ):
        async with db.async_session() as s:
            with pytest.raises(DBAPIError, match="append-only"):
                await s.execute(text(sql), {"o": org})


async def _event(db, status, age_days, payload=True) -> int:
    async with db.async_session() as s:
        row = (
            await s.execute(
                text(
                    "insert into provider_webhook_events "
                    "(provider,event_id,livemode,type,payload,status,received_at) "
                    "values ('stripe',:e,false,'t',cast(:p as jsonb),:s, now() - make_interval(days => :d)) "
                    "returning id"
                ),
                {"e": uuid.uuid4().hex, "p": '{"a":1}' if payload else None, "s": status, "d": age_days},
            )
        ).scalar()
        await s.commit()
        return row


async def test_prune_webhook_payloads(db):
    try:
        await _prune_body(db)
    finally:  # commits are real; other tests list events by status
        async with db.async_session() as s:
            await s.execute(text("delete from provider_webhook_events where provider='stripe' and type='t'"))
            await s.commit()


async def _prune_body(db):
    old_done = await _event(db, "processed", 100)
    old_ignored = await _event(db, "ignored", 100)
    old_failed = await _event(db, "failed", 100)
    old_pending = await _event(db, "pending", 100)
    recent = await _event(db, "processed", 10)
    cutoff = datetime.now(UTC) - timedelta(days=90)
    assert await db.prune_webhook_payloads(cutoff) >= 2
    async def has_payload(i):
        return await _count(db, "select count(*) from provider_webhook_events where id=:i and payload is not null", i=i)
    assert not await has_payload(old_done) and not await has_payload(old_ignored)
    assert all([await has_payload(old_failed), await has_payload(old_pending), await has_payload(recent)])
    assert await _count(db, "select count(*) from provider_webhook_events where id=:i", i=old_done) == 1
    # batch limit
    await _event(db, "processed", 100)
    await _event(db, "processed", 100)
    assert await db.prune_webhook_payloads(cutoff, limit=1) == 1
