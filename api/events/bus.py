"""Transport seam. Swapping to NATS/Kafka means a new class implementing these
two protocols; the relay and consumer framework only see the protocols.

Redis Streams implementation: one stream, one consumer group per consumer.
"""

import json
from typing import Any, Awaitable, Callable, Protocol

import redis.asyncio as aioredis
from redis.exceptions import ResponseError

STREAM = "voice42.events"
DLQ_STREAM = "voice42.events.dlq"
# Approximate trimming (~) keeps XADD cheap. 200k entries is days of history at
# current volume; the outbox (7 days) remains the durable source for replay.
STREAM_MAXLEN = 200_000
DLQ_MAXLEN = 10_000

Message = tuple[str, dict[str, Any]]  # (transport message id, envelope)


class EventPublisher(Protocol):
    async def publish(self, envelope: dict[str, Any]) -> None: ...


class EventSubscriber(Protocol):
    async def ensure_group(self, group: str) -> None: ...
    async def read(self, group: str, consumer: str, count: int, block_ms: int) -> list[Message]: ...
    async def reclaim(self, group: str, consumer: str, min_idle_ms: int, count: int) -> list[Message]: ...
    async def ack(self, group: str, msg_id: str) -> None: ...
    async def dead_letter(self, group: str, msg_id: str, envelope: dict[str, Any] | None, error: str) -> None: ...
    async def group_stats(self) -> dict[str, dict[str, int | None]]: ...


def _decode(fields: dict) -> dict[str, Any] | None:
    try:
        return json.loads(fields["envelope"])
    except Exception:  # noqa: BLE001 - a poison entry must reach the DLQ, not crash the loop
        return None


class RedisStreamBus:
    """Implements both EventPublisher and EventSubscriber."""

    def __init__(self, redis: aioredis.Redis, stream: str = STREAM, dlq: str = DLQ_STREAM):
        self.redis, self.stream, self.dlq = redis, stream, dlq

    async def publish(self, envelope: dict[str, Any]) -> None:
        await self.redis.xadd(
            self.stream,
            {"type": envelope["type"], "envelope": json.dumps(envelope)},
            maxlen=STREAM_MAXLEN,
            approximate=True,
        )

    async def ensure_group(self, group: str) -> None:
        # "0": a brand-new group replays the whole retained stream.
        try:
            await self.redis.xgroup_create(self.stream, group, id="0", mkstream=True)
        except ResponseError as e:
            if "BUSYGROUP" not in str(e):
                raise

    def _messages(self, entries) -> list[Message]:
        # A poison entry is returned with envelope == {} so the caller can DLQ it.
        return [(mid, _decode(f) or {}) for mid, f in entries]

    async def read(self, group: str, consumer: str, count: int, block_ms: int) -> list[Message]:
        res = await self.redis.xreadgroup(
            group, consumer, {self.stream: ">"}, count=count, block=block_ms or None
        )
        return self._messages(res[0][1]) if res else []

    async def reclaim(self, group: str, consumer: str, min_idle_ms: int, count: int) -> list[Message]:
        """Take over entries another (crashed) consumer left pending."""
        _next, entries, _deleted = await self.redis.xautoclaim(
            self.stream, group, consumer, min_idle_time=min_idle_ms, start_id="0-0", count=count
        )
        return self._messages([e for e in entries if e[1] is not None])

    async def ack(self, group: str, msg_id: str) -> None:
        await self.redis.xack(self.stream, group, msg_id)

    async def dead_letter(self, group: str, msg_id: str, envelope, error: str) -> None:
        await self.redis.xadd(
            self.dlq,
            {
                "group": group,
                "stream_id": msg_id,
                "error": error[:500],
                "envelope": json.dumps(envelope or {}),
            },
            maxlen=DLQ_MAXLEN,
            approximate=True,
        )

    async def group_stats(self) -> dict[str, dict[str, int | None]]:
        """{group: {"lag": undelivered entries, "pending": delivered, unacked}}."""
        try:
            groups = await self.redis.xinfo_groups(self.stream)
        except ResponseError:  # stream does not exist yet
            return {}
        return {
            g["name"]: {"lag": g.get("lag"), "pending": g.get("pending", 0)} for g in groups
        }


PublishFn = Callable[[dict[str, Any]], Awaitable[None]]
