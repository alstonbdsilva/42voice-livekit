"""Relay loop: drain the outbox into the stream, prune, publish metrics."""

import time
from datetime import UTC, datetime, timedelta

import redis.asyncio as aioredis

from api.constants import REDIS_URL
from api.db import db_client
from api.events import metrics
from api.events.bus import EventPublisher, RedisStreamBus

BATCH_SIZE = 100
RETENTION = timedelta(days=7)


def new_redis() -> aioredis.Redis:
    return aioredis.from_url(REDIS_URL, decode_responses=True)


async def drain_outbox(publisher: EventPublisher, *, budget_s: float = 4.0) -> int:
    """Relay batches until the outbox is empty, a publish fails, or the time budget ends."""
    total, deadline = 0, time.monotonic() + budget_s
    while time.monotonic() < deadline:
        n = await db_client.relay_outbox_batch(publisher.publish, BATCH_SIZE)
        total += n
        if n < BATCH_SIZE:
            break
    return total


async def prune_outbox() -> int:
    return await db_client.prune_outbox(datetime.now(UTC) - RETENTION)


async def publish_metrics(bus: RedisStreamBus) -> dict:
    snap = await metrics.collect_snapshot(await db_client.count_unpublished_outbox(), bus)
    await metrics.store_snapshot(bus.redis, snap)
    return snap
