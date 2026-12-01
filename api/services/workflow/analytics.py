"""Aggregation for the per-agent analytics view.

Pure functions over already-fetched run rows so they are easy to test. The
DB client (``WorkflowRunClient.get_workflow_run_rows_for_analytics``) owns the
query; the route owns auth and shaping.
"""

from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

DURATION_BUCKETS: list[tuple[str, float, float | None]] = [
    ("0-10s", 0, 10),
    ("10-30s", 10, 30),
    ("30-60s", 30, 60),
    ("1-2m", 60, 120),
    ("2-3m", 120, 180),
    ("3m+", 180, None),
]

MAX_RECENT_RUNS = 15


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _clean(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip().strip("\"'")


def _summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(rows)
    completed = sum(1 for r in rows if r["is_completed"])
    answered = sum(1 for r in rows if (r["duration"] or 0) > 0)
    seconds = sum(float(r["duration"] or 0) for r in rows)
    return {
        "total_calls": total,
        "completed_calls": completed,
        "answered_calls": answered,
        "success_rate": round(completed / total * 100, 1) if total else 0.0,
        "total_minutes": round(seconds / 60, 1),
        "avg_duration_seconds": round(seconds / answered, 1) if answered else 0.0,
        "total_cost_usd": round(sum(float(r["charge_usd"] or 0) for r in rows), 4),
        "inbound_calls": sum(1 for r in rows if r["call_type"] == "inbound"),
        "outbound_calls": sum(1 for r in rows if r["call_type"] != "inbound"),
    }


def build_workflow_analytics(
    rows: Iterable[dict[str, Any]],
    *,
    days: int,
    now: datetime | None = None,
    tz_offset_minutes: int = 0,
) -> dict[str, Any]:
    """Build the analytics payload from run rows covering ``2 * days``.

    Rows in the most recent ``days`` form the current period; the ``days``
    before that are only used for the previous-period comparison. Hours and
    day buckets are shifted by ``tz_offset_minutes`` (minutes east of UTC) so
    the charts follow the viewer's clock.
    """
    now = _as_utc(now or datetime.now(timezone.utc))
    offset = timedelta(minutes=tz_offset_minutes)
    period_start = now - timedelta(days=days)

    current: list[dict[str, Any]] = []
    previous: list[dict[str, Any]] = []
    for row in rows:
        created = _as_utc(row["created_at"])
        (current if created >= period_start else previous).append(
            {**row, "created_at": created}
        )

    # --- daily series (zero-filled so the chart has no gaps) --------------
    local_today = (now + offset).date()
    day_index = {
        (local_today - timedelta(days=i)): {
            "date": (local_today - timedelta(days=i)).isoformat(),
            "inbound": 0,
            "outbound": 0,
            "completed": 0,
            "minutes": 0.0,
        }
        for i in range(days - 1, -1, -1)
    }
    hourly = [0] * 24
    dispositions: Counter[str] = Counter()
    buckets: Counter[str] = Counter()

    for row in current:
        local = row["created_at"] + offset
        bucket = day_index.get(local.date())
        duration = float(row["duration"] or 0)
        if bucket is not None:
            bucket["inbound" if row["call_type"] == "inbound" else "outbound"] += 1
            bucket["completed"] += 1 if row["is_completed"] else 0
            bucket["minutes"] += duration / 60
        hourly[local.hour] += 1
        dispositions[_clean(row["disposition"]) or "UNKNOWN"] += 1
        for label, low, high in DURATION_BUCKETS:
            if duration >= low and (high is None or duration < high):
                buckets[label] += 1
                break

    daily = [
        {**d, "minutes": round(d["minutes"], 1)} for d in day_index.values()
    ]

    recent = sorted(current, key=lambda r: r["created_at"], reverse=True)[
        :MAX_RECENT_RUNS
    ]

    return {
        "days": days,
        "kpis": {
            **_summarize(current),
            "active_now": sum(1 for r in current if r["state"] == "running"),
        },
        "previous": _summarize(previous),
        "daily": daily,
        "hourly": [{"hour": h, "calls": c} for h, c in enumerate(hourly)],
        "dispositions": [
            {"name": name, "count": count} for name, count in dispositions.most_common()
        ],
        "duration_buckets": [
            {"bucket": label, "count": buckets.get(label, 0)}
            for label, _, _ in DURATION_BUCKETS
        ],
        "recent_runs": [
            {
                "id": r["id"],
                "name": r["name"],
                "created_at": r["created_at"],
                "phone_number": _clean(r["phone_number"]),
                "disposition": _clean(r["disposition"]) or "UNKNOWN",
                "duration_seconds": round(float(r["duration"] or 0), 1),
                "state": r["state"],
                "call_type": r["call_type"],
                "mode": r["mode"],
                "is_completed": bool(r["is_completed"]),
            }
            for r in recent
        ],
    }
