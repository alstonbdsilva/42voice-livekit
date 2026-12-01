from datetime import datetime, timedelta, timezone

from api.services.workflow.analytics import build_workflow_analytics

NOW = datetime(2026, 10, 3, 12, 0, tzinfo=timezone.utc)


def _row(run_id, hours_ago, **overrides):
    row = {
        "id": run_id,
        "name": f"Run {run_id}",
        "created_at": NOW - timedelta(hours=hours_ago),
        "call_type": "outbound",
        "mode": "twilio",
        "state": "completed",
        "is_completed": True,
        "duration": 90.0,
        "charge_usd": 0.5,
        "disposition": "QUALIFIED",
        "phone_number": "+911234567890",
    }
    row.update(overrides)
    return row


def test_kpis_and_previous_period_split():
    rows = [
        _row(1, 1),
        _row(2, 2, call_type="inbound", is_completed=False, duration=0, disposition=None),
        _row(3, 24 * 3),
        _row(4, 24 * 10),  # previous period (window is 7 days)
    ]
    result = build_workflow_analytics(rows, days=7, now=NOW)

    kpis = result["kpis"]
    assert kpis["total_calls"] == 3
    assert kpis["completed_calls"] == 2
    assert kpis["answered_calls"] == 2
    assert kpis["inbound_calls"] == 1
    assert kpis["outbound_calls"] == 2
    assert kpis["success_rate"] == 66.7
    assert kpis["total_cost_usd"] == 1.5
    assert result["previous"]["total_calls"] == 1


def test_daily_series_is_zero_filled_and_matches_window():
    result = build_workflow_analytics([_row(1, 1)], days=7, now=NOW)
    assert len(result["daily"]) == 7
    assert result["daily"][-1]["date"] == "2026-10-03"
    assert result["daily"][-1]["outbound"] == 1
    assert sum(d["outbound"] + d["inbound"] for d in result["daily"][:-1]) == 0


def test_timezone_offset_shifts_hour_and_day():
    # 23:30 UTC on Oct 2 is already Oct 3 05:00 in IST (+330 min).
    row = _row(1, 12.5, created_at=datetime(2026, 10, 2, 23, 30, tzinfo=timezone.utc))
    result = build_workflow_analytics([row], days=3, now=NOW, tz_offset_minutes=330)
    assert result["hourly"][5]["calls"] == 1
    assert result["daily"][-1]["date"] == "2026-10-03"
    assert result["daily"][-1]["outbound"] == 1


def test_dispositions_duration_buckets_and_recent_runs():
    rows = [
        _row(1, 1, disposition='"QUALIFIED"', duration=45),
        _row(2, 2, disposition="QUALIFIED", duration=200),
        _row(3, 3, disposition=None, duration=5),
    ]
    result = build_workflow_analytics(rows, days=7, now=NOW)

    assert result["dispositions"][0] == {"name": "QUALIFIED", "count": 2}
    assert {"name": "UNKNOWN", "count": 1} in result["dispositions"]
    buckets = {b["bucket"]: b["count"] for b in result["duration_buckets"]}
    assert buckets["30-60s"] == 1 and buckets["3m+"] == 1 and buckets["0-10s"] == 1
    assert [r["id"] for r in result["recent_runs"]] == [1, 2, 3]
    assert result["recent_runs"][2]["disposition"] == "UNKNOWN"


def test_empty_window_is_safe():
    result = build_workflow_analytics([], days=14, now=NOW)
    assert result["kpis"]["total_calls"] == 0
    assert result["kpis"]["success_rate"] == 0.0
    assert len(result["daily"]) == 14
    assert result["recent_runs"] == []
