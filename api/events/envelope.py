"""CloudEvents-style envelope built from an outbox row."""

from typing import Any


def build_envelope(row: Any) -> dict[str, Any]:
    return {
        "id": row.event_id,
        "type": row.event_type,
        "version": row.event_version,
        "source": row.source,
        "time": row.occurred_at.isoformat(),
        "organization_id": row.organization_id,
        "subject": f"{row.aggregate_type}/{row.aggregate_id}",
        "data": row.payload,
    }
