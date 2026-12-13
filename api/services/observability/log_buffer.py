"""Recent warnings and errors, kept in Redis for the developer console.

A loguru sink pushes every WARNING-or-worse record from this process into one
capped Redis list, so the console shows the API workers and the background
workers together. It is a convenience view of the last MAX_ENTRIES lines, not
a log archive: stdout / the log file stay the source of truth.
"""

import json

import redis
import redis.asyncio as aioredis

from api.constants import REDIS_URL

KEY = "dev:recent_logs"
MAX_ENTRIES = 1000
MAX_MESSAGE_CHARS = 2000
_LEVELS = {"WARNING": 30, "ERROR": 40, "CRITICAL": 50}

_sync_client: redis.Redis | None = None
_async_client: aioredis.Redis | None = None


def entry_from_record(record) -> dict:
    exc = record["exception"]
    return {
        "ts": record["time"].isoformat(),
        "level": record["level"].name,
        "message": str(record["message"])[:MAX_MESSAGE_CHARS],
        "source": f"{record['file'].name}:{record['line']}",
        "run_id": record["extra"].get("run_id"),
        "exception": (
            f"{exc.type.__name__}: {exc.value}"[:MAX_MESSAGE_CHARS]
            if exc and exc.type
            else None
        ),
        "process": f"{record['process'].name}:{record['process'].id}",
    }


def _sink(message) -> None:
    # Runs on loguru's writer thread (enqueue=True), never on the event loop.
    # Must not log: that would feed itself.
    global _sync_client
    if _sync_client is None:
        _sync_client = redis.Redis.from_url(
            REDIS_URL, socket_timeout=1, socket_connect_timeout=1
        )
    pipe = _sync_client.pipeline()
    pipe.lpush(KEY, json.dumps(entry_from_record(message.record), default=str))
    pipe.ltrim(KEY, 0, MAX_ENTRIES - 1)
    pipe.execute()


def install(logger) -> None:
    # catch=True: a Redis outage drops these copies, never the request.
    logger.add(_sink, level="WARNING", enqueue=True, catch=True)


async def read_recent(level: str = "WARNING", limit: int = 200) -> list[dict]:
    """Newest first, at ``level`` or worse."""
    global _async_client
    if _async_client is None:
        _async_client = aioredis.from_url(
            REDIS_URL, decode_responses=True, socket_timeout=2, socket_connect_timeout=2
        )
    floor = _LEVELS.get(level.upper(), 30)
    out: list[dict] = []
    for raw in await _async_client.lrange(KEY, 0, MAX_ENTRIES - 1):
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        if _LEVELS.get(entry.get("level"), 0) >= floor:
            out.append(entry)
            if len(out) >= limit:
                break
    return out
