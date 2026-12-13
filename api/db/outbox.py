"""Transactional outbox writer.

Call inside the same session/transaction as the state change; the caller commits.
The relay (api/events/relay.py) publishes rows where ``published_at IS NULL``.
"""

from typing import Any
from uuid import uuid4

from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from api.db.models import OutboxEventModel
from api.events.schemas_registry import UnknownEventSchema, validation_errors


async def add_outbox_event(
    session: AsyncSession,
    *,
    event_type: str,
    aggregate_type: str,
    aggregate_id: str | int,
    source: str,
    data: dict[str, Any],
    organization_id: int | None = None,
    event_version: int = 1,
) -> OutboxEventModel:
    # Never fail the caller's transaction over a schema problem; tests assert validity.
    try:
        errors = validation_errors(event_type, event_version, data)
    except UnknownEventSchema:
        errors = [f"no schema for {event_type} v{event_version}"]
    if errors:
        logger.error(f"outbox event {event_type} violates its schema: {errors}")
    event = OutboxEventModel(
        event_id=f"evt_{uuid4().hex}",
        event_type=event_type,
        event_version=event_version,
        aggregate_type=aggregate_type,
        aggregate_id=str(aggregate_id),
        source=source,
        payload=data,
        organization_id=organization_id,
    )
    session.add(event)
    await session.flush()
    return event
