"""Outbox relay data access: claim, publish, mark; prune; backlog count."""

from datetime import UTC, datetime
from typing import Any, Awaitable, Callable

from loguru import logger
from sqlalchemy import delete, func, select

from api.db.base_client import BaseDBClient
from api.db.models import OutboxEventModel
from api.events.envelope import build_envelope


class OutboxClient(BaseDBClient):
    async def relay_outbox_batch(
        self, publish: Callable[[dict[str, Any]], Awaitable[None]], batch_size: int = 100
    ) -> int:
        """Publish up to `batch_size` unpublished rows, oldest first.

        Rows are claimed with FOR UPDATE SKIP LOCKED, so concurrent relays take
        disjoint rows. On a publish failure the row's `attempts` is bumped and the
        batch stops (the transport is most likely down; keeps order within a
        relay). A crash after publish but before commit re-publishes the row;
        consumers dedupe on the event id. Returns the number published.
        """
        published = 0
        async with self.async_session() as s:
            rows = (
                (
                    await s.execute(
                        select(OutboxEventModel)
                        .where(OutboxEventModel.published_at.is_(None))
                        .order_by(OutboxEventModel.id)
                        .limit(batch_size)
                        .with_for_update(skip_locked=True)
                    )
                )
                .scalars()
                .all()
            )
            for row in rows:
                try:
                    await publish(build_envelope(row))
                except Exception as e:  # noqa: BLE001
                    row.attempts += 1
                    logger.warning(f"outbox {row.event_id} publish failed ({row.attempts}): {e}")
                    break
                row.published_at = datetime.now(UTC)
                published += 1
            await s.commit()
        return published

    async def prune_outbox(self, before: datetime) -> int:
        async with self.async_session() as s:
            res = await s.execute(
                delete(OutboxEventModel).where(
                    OutboxEventModel.published_at.is_not(None),
                    OutboxEventModel.published_at < before,
                )
            )
            await s.commit()
            return res.rowcount or 0

    async def count_unpublished_outbox(self) -> int:
        async with self.async_session() as s:
            return (
                await s.execute(
                    select(func.count())
                    .select_from(OutboxEventModel)
                    .where(OutboxEventModel.published_at.is_(None))
                )
            ).scalar_one()
