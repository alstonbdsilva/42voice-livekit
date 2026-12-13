"""ARQ tasks: outbox relay, stream consumers, outbox prune.

Registered through FUNCTIONS / CRON_JOBS like the billing task modules.
"""

from arq import cron
from loguru import logger

from api.events import relay
from api.events.bus import RedisStreamBus
from api.events.run_consumers import drain_consumers


async def _with_bus(fn):
    redis = relay.new_redis()
    try:
        return await fn(RedisStreamBus(redis))
    finally:
        await redis.aclose()


async def relay_outbox(ctx) -> int:
    """Publish pending outbox rows, then refresh the lag/backlog snapshot. Never raises."""
    try:

        async def go(bus):
            n = await relay.drain_outbox(bus)
            await relay.publish_metrics(bus)
            return n

        return await _with_bus(go)
    except Exception:
        logger.exception("outbox relay failed")
        return 0


async def run_event_consumers(ctx) -> int:
    try:
        return await _with_bus(drain_consumers)
    except Exception:
        logger.exception("event consumers failed")
        return 0


async def prune_outbox(ctx) -> int:
    try:
        return await relay.prune_outbox()
    except Exception:
        logger.exception("outbox prune failed")
        return 0


FUNCTIONS = [relay_outbox, run_event_consumers, prune_outbox]
CRON_JOBS = [
    cron(relay_outbox, second=set(range(0, 60, 5)), run_at_startup=True),
    cron(run_event_consumers, second=set(range(2, 60, 5)), run_at_startup=True),
    cron(prune_outbox, hour=3, minute=17),
]
