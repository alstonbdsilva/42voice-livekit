"""Run every registered consumer for one bounded pass."""

import time

from api.events.bus import RedisStreamBus
from api.events.consumer import run_once
from api.events.consumers import CONSUMERS

CONSUMER_NAME = "arq-worker"


async def drain_consumers(bus: RedisStreamBus, *, budget_s: float = 20.0) -> int:
    """Each consumer runs until its group is caught up or the budget ends."""
    handled, deadline = 0, time.monotonic() + budget_s
    for consumer in CONSUMERS:
        while time.monotonic() < deadline:
            n = await run_once(bus, bus.redis, consumer, CONSUMER_NAME, count=100)
            handled += n
            if n < 100:
                break
    return handled
