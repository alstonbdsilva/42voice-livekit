"""Consumer framework: consumer groups, idempotency, ack-after-success,
pending reclaim, dead-letter.

Idempotency store: Redis keys ``events:done:<group>:<event id>`` with a TTL
equal to the outbox retention (7 days). Chosen over a processed-events table
because Redis is already the transport's dependency, it needs no migration and
no per-event row churn, and every duplicate source (relay re-publish after a
failed commit, XAUTOCLAIM after a crash) falls inside that window. The marker is
written after the handler succeeds, so a crash between the two re-runs the
handler: handlers must tolerate an occasional repeat (at-least-once). A handler
whose side effects live in Postgres (a future billing-consumer) should instead
record the event id in the same transaction as its writes.
"""

from dataclasses import dataclass
from typing import Any, Awaitable, Callable

import redis.asyncio as aioredis
from loguru import logger

from api.events.bus import EventSubscriber

DONE_TTL_S = 7 * 24 * 3600
FAIL_TTL_S = 24 * 3600
MAX_FAILURES = 5
RECLAIM_IDLE_MS = 60_000

Handler = Callable[[dict[str, Any]], Awaitable[None]]


@dataclass(frozen=True)
class Consumer:
    group: str  # also the consumer-group name
    handler: Handler
    types: frozenset[str] | None = None  # None = every event


def _done_key(group: str, event_id: str) -> str:
    return f"events:done:{group}:{event_id}"


def _fail_key(group: str, event_id: str) -> str:
    return f"events:fail:{group}:{event_id}"


async def _handle(
    bus: EventSubscriber,
    redis: aioredis.Redis,
    consumer: Consumer,
    msg_id: str,
    envelope: dict[str, Any],
    max_failures: int,
) -> bool:
    """Process one message. Returns True if the handler ran successfully."""
    group = consumer.group
    event_id = envelope.get("id")
    if not event_id or "type" not in envelope:
        await bus.dead_letter(group, msg_id, envelope, "malformed envelope")
        await bus.ack(group, msg_id)
        return False
    if consumer.types is not None and envelope["type"] not in consumer.types:
        await bus.ack(group, msg_id)
        return False
    if await redis.exists(_done_key(group, event_id)):
        await bus.ack(group, msg_id)  # duplicate delivery: already handled
        return False
    try:
        await consumer.handler(envelope)
    except Exception as e:  # noqa: BLE001
        failures = await redis.incr(_fail_key(group, event_id))
        await redis.expire(_fail_key(group, event_id), FAIL_TTL_S)
        logger.warning(f"{group}: {event_id} failed ({failures}/{max_failures}): {e}")
        if failures >= max_failures:
            await bus.dead_letter(group, msg_id, envelope, repr(e))
            await bus.ack(group, msg_id)
        # else: stays pending; reclaimed after RECLAIM_IDLE_MS and retried
        return False
    await redis.set(_done_key(group, event_id), 1, ex=DONE_TTL_S)
    await bus.ack(group, msg_id)
    return True


async def run_once(
    bus: EventSubscriber,
    redis: aioredis.Redis,
    consumer: Consumer,
    name: str,
    *,
    count: int = 100,
    reclaim_idle_ms: int = RECLAIM_IDLE_MS,
    max_failures: int = MAX_FAILURES,
) -> int:
    """One non-blocking pass: reclaim stale pending, then read new entries.

    Returns the number of messages handled successfully.
    """
    await bus.ensure_group(consumer.group)
    ok = 0
    batch = await bus.reclaim(consumer.group, name, reclaim_idle_ms, count)
    batch += await bus.read(consumer.group, name, count, 0)
    for msg_id, envelope in batch:
        ok += await _handle(bus, redis, consumer, msg_id, envelope, max_failures)
    return ok
