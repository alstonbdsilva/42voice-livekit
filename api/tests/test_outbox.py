"""Outbox writer: row commits with the caller's transaction, rolls back with it."""

from sqlalchemy import select

from api.db.models import OutboxEventModel
from api.db.outbox import add_outbox_event


async def test_outbox_event_written_in_callers_transaction(async_session):
    event = await add_outbox_event(
        async_session,
        event_type="call.ended",
        aggregate_type="workflow_run",
        aggregate_id=9876,
        source="api/workflow_run",
        data={"workflow_run_id": 9876, "duration_seconds": 184.2},
        organization_id=None,
    )
    row = (
        await async_session.execute(
            select(OutboxEventModel).where(OutboxEventModel.id == event.id)
        )
    ).scalar_one()
    assert row.event_id.startswith("evt_")
    assert row.aggregate_id == "9876"
    assert row.event_version == 1
    assert row.attempts == 0
    assert row.published_at is None
    assert row.payload["workflow_run_id"] == 9876
