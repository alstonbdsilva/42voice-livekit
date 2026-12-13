"""Phase S1: outbox relay, schemas, consumer framework, metrics."""

import asyncio
import json
import os
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
import redis.asyncio as aioredis
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from api.db import db_client
from api.db.models import OrganizationModel, OutboxEventModel, UserModel
from api.db.outbox import add_outbox_event
from api.events import consumers, metrics
from api.events.bus import RedisStreamBus
from api.events.consumer import Consumer, run_once
from api.events.relay import drain_outbox
from api.events.schemas_registry import catalog, validation_errors

SPEC_CATALOG = {
    "user.signed_up", "trial.granted", "trial.expired", "call.started", "call.ended",
    "chat.session.ended", "usage.recorded", "payment.succeeded", "payment.failed",
    "subscription.renewed", "subscription.canceled", "webhook.delivery.dead_lettered",
    "trunk.health.changed",
}  # fmt: skip

SAMPLES = {
    "user.signed_up": {"user_id": 1, "provider_id": "p", "role": "normal_user"},
    "trial.granted": {"organization_id": 1, "days": 14, "minutes": "100", "user_id": None},
    "call.ended": {"workflow_run_id": 1, "workflow_id": 2, "duration_seconds": 3.5, "channel": "outbound", "mode": "twilio"},
    "usage.recorded": {"workflow_run_id": 1, "txn_id": 9, "minutes": "1.5", "consumed_minutes": "1.5", "overage_minutes": "0"},
    "payment.succeeded": {"provider": "razorpay", "order_id": "o", "amount_minor": 100, "currency": "INR"},
    "payment.failed": {"provider": "razorpay", "order_id": None, "failure_code": "x"},
    "subscription.renewed": {"provider": "s", "provider_subscription_id": "sub", "provider_invoice_id": "in"},
    "subscription.canceled": {"provider": "s", "provider_subscription_id": None},
}  # fmt: skip


# ----------------------------------------------------------------- schemas
def test_catalog_matches_spec():
    assert set(catalog()) == SPEC_CATALOG


def test_every_emitted_type_has_a_schema():
    api_dir = Path(__file__).resolve().parents[1]
    emitted = set()
    for p in api_dir.rglob("*.py"):
        if "tests" in p.parts or "venv" in p.parts:
            continue
        src = p.read_text(encoding="utf-8")
        emitted |= set(re.findall(r'event_type\s*=\s*"([a-z_.]+)"', src))
    emitted |= {"payment.succeeded", "payment.failed", "subscription.renewed", "subscription.canceled"}
    assert {"call.ended", "usage.recorded", "user.signed_up", "trial.granted"} <= emitted
    assert emitted <= set(catalog()), emitted - set(catalog())


@pytest.mark.parametrize("event_type,data", SAMPLES.items())
def test_samples_validate(event_type, data):
    assert validation_errors(event_type, 1, data) == []


def test_invalid_payload_rejected():
    assert validation_errors("call.ended", 1, {"workflow_run_id": "nope"})


# ------------------------------------------------------------------ fixtures
@pytest.fixture
async def redis_client():
    client = aioredis.from_url(os.environ["REDIS_URL"], decode_responses=True)
    yield client
    await client.aclose()


@pytest.fixture
async def bus(redis_client):
    name = f"t:{uuid.uuid4().hex}"
    b = RedisStreamBus(redis_client, stream=name, dlq=f"{name}:dlq")
    yield b
    await redis_client.delete(b.stream, b.dlq)


@pytest.fixture
async def real_db(test_engine):
    """db_client on real (committing) sessions; outbox table emptied around each test."""
    original = db_client.async_session
    maker = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    db_client.async_session = maker
    async with maker() as s:
        await s.execute(delete(OutboxEventModel))
        await s.commit()
    yield maker
    async with maker() as s:
        await s.execute(delete(OutboxEventModel))
        await s.commit()
    db_client.async_session = original


def _env(event_id=None, type_="call.ended", org=1, **data):
    return {
        "id": event_id or f"evt_{uuid.uuid4().hex}",
        "type": type_,
        "version": 1,
        "source": "test",
        "time": datetime.now(UTC).isoformat(),
        "organization_id": org,
        "subject": "workflow_run/1",
        "data": data or SAMPLES["call.ended"],
    }


async def _seed(maker, n, event_type="call.ended"):
    async with maker() as s:
        for i in range(n):
            await add_outbox_event(
                s, event_type=event_type, aggregate_type="workflow_run", aggregate_id=i,
                source="api/test", organization_id=1, data=SAMPLES[event_type],
            )  # fmt: skip
        await s.commit()


# --------------------------------------------------------------------- relay
async def test_relay_publishes_envelope_and_marks_published(real_db, bus):
    await _seed(real_db, 3)
    assert await drain_outbox(bus) == 3
    assert await bus.redis.xlen(bus.stream) == 3
    _, fields = (await bus.redis.xrange(bus.stream))[0]
    env = json.loads(fields["envelope"])
    assert env["type"] == "call.ended" and env["version"] == 1
    assert env["id"].startswith("evt_") and env["subject"] == "workflow_run/0"
    assert env["organization_id"] == 1 and validation_errors("call.ended", 1, env["data"]) == []
    assert await db_client.count_unpublished_outbox() == 0
    assert await drain_outbox(bus) == 0  # nothing re-published


async def test_relay_failure_increments_attempts_and_retries(real_db, bus):
    await _seed(real_db, 2)
    boom = AsyncMock(side_effect=RuntimeError("redis down"))
    assert await db_client.relay_outbox_batch(boom) == 0
    async with real_db() as s:
        rows = (await s.execute(select(OutboxEventModel).order_by(OutboxEventModel.id))).scalars().all()
    assert [r.attempts for r in rows] == [1, 0] and all(r.published_at is None for r in rows)
    assert await drain_outbox(bus) == 2  # recovers once the transport is back


async def test_two_concurrent_relays_publish_each_row_once(real_db):
    await _seed(real_db, 20)
    seen: list[str] = []

    async def publish(env):
        await asyncio.sleep(0.02)  # hold the row locks so the relays overlap
        seen.append(env["id"])

    a, b = await asyncio.gather(
        db_client.relay_outbox_batch(publish, 20), db_client.relay_outbox_batch(publish, 20)
    )
    assert a + b == 20 and len(seen) == len(set(seen)) == 20
    assert await db_client.count_unpublished_outbox() == 0


async def test_rolled_back_transaction_publishes_nothing(real_db, bus):
    async with real_db() as s:
        await add_outbox_event(
            s, event_type="call.ended", aggregate_type="workflow_run", aggregate_id=1,
            source="api/test", data=SAMPLES["call.ended"],
        )  # fmt: skip
        await s.rollback()
    assert await drain_outbox(bus) == 0
    assert await bus.redis.xlen(bus.stream) == 0


async def test_prune_removes_only_old_published(real_db):
    await _seed(real_db, 3)
    async with real_db() as s:
        rows = (await s.execute(select(OutboxEventModel).order_by(OutboxEventModel.id))).scalars().all()
        rows[0].published_at = datetime.now(UTC) - timedelta(days=8)
        rows[1].published_at = datetime.now(UTC) - timedelta(days=1)
        await s.commit()
    assert await db_client.prune_outbox(datetime.now(UTC) - timedelta(days=7)) == 1
    async with real_db() as s:
        assert (await s.execute(text("select count(*) from outbox_events"))).scalar() == 2


# ---------------------------------------------------------- emit sites (db)
async def _make_run(db_session, async_session):
    suffix = uuid.uuid4().hex
    org = OrganizationModel(provider_id=f"s1-org-{suffix}")
    async_session.add(org)
    await async_session.flush()
    user = UserModel(provider_id=f"s1-user-{suffix}", selected_organization_id=org.id)
    async_session.add(user)
    await async_session.flush()
    wf = await db_session.create_workflow(
        name="s1", workflow_definition={}, user_id=user.id, organization_id=org.id
    )
    run = await db_session.create_workflow_run(
        "r", wf.id, "smallwebrtc", user.id, organization_id=org.id
    )
    return org, run


async def _call_ended_rows(async_session, run_id):
    return (
        await async_session.execute(
            select(OutboxEventModel).where(
                OutboxEventModel.event_type == "call.ended",
                OutboxEventModel.aggregate_id == str(run_id),
            )
        )
    ).scalars().all()


async def test_completed_run_emits_call_ended_once(db_session, async_session):
    org, run = await _make_run(db_session, async_session)
    await db_session.update_workflow_run(run.id, usage_info={"call_duration_seconds": 12.5})
    assert await _call_ended_rows(async_session, run.id) == []  # not completed yet
    await db_session.update_workflow_run(run.id, is_completed=True)
    await db_session.update_workflow_run(run.id, is_completed=True)  # repeat
    rows = await _call_ended_rows(async_session, run.id)
    assert len(rows) == 1
    assert rows[0].organization_id == org.id and rows[0].payload["duration_seconds"] == 12.5
    assert validation_errors("call.ended", 1, rows[0].payload) == []


async def test_failed_commit_of_run_completion_emits_nothing(db_session, async_session):
    _, run = await _make_run(db_session, async_session)
    run_id = run.id
    with patch.object(type(async_session), "commit", AsyncMock(side_effect=RuntimeError("boom"))):
        with pytest.raises(RuntimeError):
            await db_session.update_workflow_run(run_id, is_completed=True)
    assert await _call_ended_rows(async_session, run_id) == []


async def test_trial_grant_emits_trial_granted(db_session, async_session):
    org, _ = await _make_run(db_session, async_session)
    h = uuid.uuid4().hex
    grant = await db_session.create_trial_grant(org.id, email_hash=h, days=14, minutes=60)
    assert grant is not None
    assert await db_session.create_trial_grant(org.id, email_hash=h, days=14, minutes=60) is None
    rows = (
        await async_session.execute(
            select(OutboxEventModel).where(
                OutboxEventModel.event_type == "trial.granted",
                OutboxEventModel.organization_id == org.id,
            )
        )
    ).scalars().all()
    assert len(rows) == 1 and validation_errors("trial.granted", 1, rows[0].payload) == []


async def test_signup_flag_emits_user_signed_up(db_session, async_session):
    email = f"{uuid.uuid4().hex}@example.com"
    user = await db_session.create_user_with_email(email, None, emit_signed_up=True)
    plain = await db_session.create_user_with_email(f"x{email}", None)
    rows = (
        await async_session.execute(
            select(OutboxEventModel).where(OutboxEventModel.event_type == "user.signed_up")
        )
    ).scalars().all()
    ids = {r.payload["user_id"] for r in rows}
    assert user.id in ids and plain.id not in ids
    assert validation_errors("user.signed_up", 1, rows[0].payload) == []


async def test_settle_usage_emits_usage_recorded_once(db_session, async_session):
    org, run = await _make_run(db_session, async_session)
    await db_session.grant_minutes(org.id, 100, "trial", f"g:{uuid.uuid4().hex}", None)
    for _ in range(2):  # idempotent settle
        await db_session.settle_usage(org.id, run.id, 2.5)
    rows = (
        await async_session.execute(
            select(OutboxEventModel).where(
                OutboxEventModel.event_type == "usage.recorded",
                OutboxEventModel.organization_id == org.id,
            )
        )
    ).scalars().all()
    assert len(rows) == 1 and rows[0].payload["consumed_minutes"] == "2.500"
    assert validation_errors("usage.recorded", 1, rows[0].payload) == []


# ------------------------------------------------------------------ consumers
def _collector():
    got = []

    async def handler(env):
        got.append(env["id"])

    return got, handler


async def test_stopped_consumer_catches_up_without_loss(bus):
    group = f"g-{uuid.uuid4().hex}"
    got, handler = _collector()
    c = Consumer(group, handler)
    sent = []
    for _ in range(3):
        sent.append(_env())
        await bus.publish(sent[-1])
    assert await run_once(bus, bus.redis, c, "w1") == 3
    # consumer is down while more events arrive
    for _ in range(4):
        sent.append(_env())
        await bus.publish(sent[-1])
    assert await run_once(bus, bus.redis, c, "w1") == 4  # restart: catches up
    assert got == [e["id"] for e in sent]


async def test_duplicate_delivery_handled_once(bus):
    got, handler = _collector()
    c = Consumer(f"g-{uuid.uuid4().hex}", handler)
    env = _env()
    await bus.publish(env)
    await bus.publish(env)  # relay re-publish after a failed commit
    assert await run_once(bus, bus.redis, c, "w1") == 1
    assert got == [env["id"]]
    assert (await bus.group_stats())[c.group]["pending"] == 0


async def test_crashed_consumer_messages_are_reclaimed(bus):
    got, handler = _collector()
    c = Consumer(f"g-{uuid.uuid4().hex}", handler)
    env = _env()
    await bus.publish(env)
    await bus.ensure_group(c.group)
    assert len(await bus.read(c.group, "dead-worker", 10, 0)) == 1  # read, never acked
    assert await run_once(bus, bus.redis, c, "w2", reclaim_idle_ms=0) == 1
    assert got == [env["id"]]


async def test_failing_handler_retries_then_dead_letters(bus):
    calls = []

    async def handler(env):
        calls.append(env["id"])
        raise RuntimeError("nope")

    c = Consumer(f"g-{uuid.uuid4().hex}", handler)
    env = _env()
    await bus.publish(env)
    for _ in range(5):
        await run_once(bus, bus.redis, c, "w1", reclaim_idle_ms=0, max_failures=3)
    assert len(calls) == 3  # not retried after dead-lettering
    dlq = await bus.redis.xrange(bus.dlq)
    assert len(dlq) == 1 and dlq[0][1]["group"] == c.group
    assert json.loads(dlq[0][1]["envelope"])["id"] == env["id"]
    assert (await bus.group_stats())[c.group]["pending"] == 0


async def test_type_filter_and_poison_entry(bus):
    got, handler = _collector()
    c = Consumer(f"g-{uuid.uuid4().hex}", handler, frozenset({"call.ended"}))
    await bus.publish(_env(type_="trial.expired"))
    await bus.redis.xadd(bus.stream, {"type": "x", "envelope": "{not json"})
    keep = _env()
    await bus.publish(keep)
    assert await run_once(bus, bus.redis, c, "w1") == 1
    assert got == [keep["id"]]
    assert len(await bus.redis.xrange(bus.dlq)) == 1  # poison entry parked, loop survived


async def test_relay_to_consumer_end_to_end(real_db, bus):
    got, handler = _collector()
    c = Consumer(f"g-{uuid.uuid4().hex}", handler)
    await _seed(real_db, 5)
    await drain_outbox(bus)
    assert await run_once(bus, bus.redis, c, "w1") == 5 and len(got) == 5


async def test_analytics_consumer_forwards_and_is_noop_without_posthog():
    env = _env(type_="user.signed_up", **SAMPLES["user.signed_up"])
    with patch.object(consumers, "capture_event") as cap:
        await consumers.analytics_handler(env)
    kw = cap.call_args.kwargs
    assert kw["event"] == "event.user.signed_up" and kw["distinct_id"] == "p"
    await consumers.analytics_handler(_env())  # PostHog unconfigured here: must not raise
    await consumers.notify_handler(_env(type_="trial.granted"))


# -------------------------------------------------------------------- metrics
async def test_lag_metric_reflects_backlog(bus, redis_client):
    got, handler = _collector()
    c = Consumer(f"g-{uuid.uuid4().hex}", handler)
    await bus.ensure_group(c.group)
    for _ in range(7):
        await bus.publish(_env())
    snap = await metrics.collect_snapshot(4, bus)
    assert snap["groups"][c.group] == {"lag": 7, "pending": 0}
    assert metrics.backlog_observations(snap) == [(4, {})]
    assert (7, {"group": c.group}) in metrics.lag_observations(snap)
    await run_once(bus, bus.redis, c, "w1", count=3)
    snap = await metrics.collect_snapshot(0, bus)
    assert snap["groups"][c.group] == {"lag": 4, "pending": 0}  # 3 of 7 consumed
    await run_once(bus, bus.redis, c, "w1")
    snap = await metrics.collect_snapshot(0, bus)
    assert snap["groups"][c.group]["lag"] == 0
    # shared snapshot round-trip used by the Prometheus callbacks
    await metrics.store_snapshot(redis_client, snap)
    try:
        assert metrics.read_snapshot_sync(os.environ["REDIS_URL"])["outbox_backlog"] == 0
    finally:
        await redis_client.delete(metrics.SNAPSHOT_KEY)


# ------------------------------------------------------- billing emit sites
async def test_billing_events_emit_in_apply_transaction(test_engine, monkeypatch):
    import api.services.billing.events as events_mod
    from api.db.db_client import DBClient
    from api.services.billing.providers import base
    from api.services.billing.providers.fake import FakeProvider
    from api.tests import test_billing_webhooks as w

    client = DBClient()
    monkeypatch.setattr(events_mod, "db_client", client)
    provider = FakeProvider(livemode=False)
    base.register_provider(provider)
    try:
        org, plan, price = await w._setup(client)
        order = await w._payment(client, org, plan, price)
        row = await w._store(client, [w._paid(order)])
        assert await events_mod.process_webhook_event(row) == "processed"
        assert await events_mod.process_webhook_event(row) == "processed"  # replay: no 2nd event
        # a failing apply (unknown order) rolls back, so no event either
        bad = await w._store(client, [w._paid(str(uuid.uuid4()))])
        with pytest.raises(LookupError):
            await events_mod.process_webhook_event(bad)
        async with client.async_session() as s:
            rows = (
                await s.execute(
                    select(OutboxEventModel).where(OutboxEventModel.organization_id == org)
                )
            ).scalars().all()
        assert [(r.event_type, r.organization_id) for r in rows] == [("payment.succeeded", org)]
        assert validation_errors("payment.succeeded", 1, rows[0].payload) == []
        async with client.async_session() as s:
            await s.execute(delete(OutboxEventModel).where(OutboxEventModel.organization_id == org))
            await s.commit()
    finally:
        base._instances.pop(provider.code, None)
        await client.engine.dispose()
