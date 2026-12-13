"""Relay backlog and consumer lag for Prometheus.

The relay cron (arq worker) writes a snapshot to Redis; each API worker's
Prometheus gauges read it on scrape. Gauges are process-local in this codebase,
so a shared snapshot is what lets any scraped worker report fleet-wide numbers.
"""

import json
from typing import Any

import redis as sync_redis
import redis.asyncio as aioredis

from api.events.bus import RedisStreamBus

SNAPSHOT_KEY = "events:metrics"
SNAPSHOT_TTL_S = 120  # stale snapshot (relay down) disappears instead of lying


async def collect_snapshot(backlog: int, bus: RedisStreamBus) -> dict[str, Any]:
    return {"outbox_backlog": backlog, "groups": await bus.group_stats()}


async def store_snapshot(redis: aioredis.Redis, snapshot: dict[str, Any]) -> None:
    await redis.set(SNAPSHOT_KEY, json.dumps(snapshot), ex=SNAPSHOT_TTL_S)


def read_snapshot_sync(redis_url: str) -> dict[str, Any] | None:
    """Sync read for Prometheus callbacks; never raises."""
    try:
        client = sync_redis.Redis.from_url(redis_url, socket_timeout=0.5, socket_connect_timeout=0.5)
        try:
            raw = client.get(SNAPSHOT_KEY)
        finally:
            client.close()
        return json.loads(raw) if raw else None
    except Exception:  # noqa: BLE001
        return None


def backlog_observations(snapshot: dict[str, Any] | None) -> list[tuple[int, dict]]:
    return [] if snapshot is None else [(snapshot["outbox_backlog"], {})]


def lag_observations(snapshot: dict[str, Any] | None, field: str = "lag") -> list[tuple[int, dict]]:
    """(value, attributes) per consumer group; groups with unknown lag are skipped."""
    if snapshot is None:
        return []
    return [
        (stats[field], {"group": group})
        for group, stats in snapshot["groups"].items()
        if stats.get(field) is not None
    ]
