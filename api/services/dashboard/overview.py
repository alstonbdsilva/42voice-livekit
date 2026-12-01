"""Builds the role-based Overview payload from already-fetched rows.

Pure functions (no I/O) so the numbers are easy to test. The route decides the
scope and fetches the rows; this module only aggregates. It reuses
``build_workflow_analytics`` so the dashboard, the per-agent page and the
reports all agree on what a "call", "completed" and "minute" mean.
"""

import re
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable, Literal

from api.services.workflow.analytics import _as_utc, _clean, build_workflow_analytics

Role = Literal["superadmin", "partner", "client"]

MAX_LEADERS = 6
MAX_ACTIVITY = 8
STALE_RUNNING_AFTER = timedelta(hours=2)


def parse_appointment_time(raw: str | None) -> tuple[str, int | None]:
    """Normalise "11:00 AM" / "3 pm" / "15:30" to ("HH:MM", minutes).

    Returns the original text and ``None`` when it can't be understood so a
    bad value never breaks the whole dashboard.
    """
    text = (raw or "").strip()
    match = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*([AaPp][Mm])?", text)
    if not match:
        return text, None
    hour, minute, meridiem = int(match[1]), int(match[2] or 0), match[3]
    if minute > 59:
        return text, None
    if meridiem:
        if not 1 <= hour <= 12:
            return text, None
        hour = hour % 12 + (12 if meridiem.lower() == "pm" else 0)
    elif hour > 23:
        return text, None
    return f"{hour:02d}:{minute:02d}", hour * 60 + minute


def _group(rows: Iterable[dict[str, Any]], key: str) -> dict[Any, dict[str, float]]:
    stats: dict[Any, dict[str, float]] = defaultdict(
        lambda: {"calls": 0, "completed": 0, "answered": 0, "seconds": 0.0}
    )
    for r in rows:
        s = stats[r[key]]
        s["calls"] += 1
        s["completed"] += 1 if r["is_completed"] else 0
        duration = float(r["duration"] or 0)
        s["answered"] += 1 if duration > 0 else 0
        s["seconds"] += duration
    return stats


def _entity(stats: dict[str, float] | None) -> dict[str, Any]:
    s = stats or {"calls": 0, "completed": 0, "answered": 0, "seconds": 0.0}
    calls = int(s["calls"])
    return {
        "calls": calls,
        "minutes": round(s["seconds"] / 60, 1),
        "success_rate": round(s["completed"] / calls * 100, 1) if calls else 0.0,
        "avg_duration_seconds": (
            round(s["seconds"] / s["answered"], 1) if s["answered"] else 0.0
        ),
    }


def _hourly_today(
    rows: list[dict[str, Any]], now: datetime, offset: timedelta
) -> list[dict[str, Any]]:
    """Calls placed / answered per hour for the viewer's current day so far."""
    local_now = now + offset
    today = local_now.date()
    calls = [0] * 24
    answered = [0] * 24
    for r in rows:
        local = _as_utc(r["created_at"]) + offset
        if local.date() != today:
            continue
        calls[local.hour] += 1
        if float(r["duration"] or 0) > 0:
            answered[local.hour] += 1
    return [
        {"hour": f"{h:02d}:00", "calls": calls[h], "answered": answered[h]}
        for h in range(local_now.hour + 1)
    ]


def _agenda(
    appointments: list[Any], today: date, week_days: int = 7
) -> dict[str, Any]:
    by_day: dict[str, int] = defaultdict(int)
    today_items: list[dict[str, Any]] = []
    for apt in appointments:
        if (apt.status or "").lower() == "cancelled":
            continue
        by_day[apt.date] += 1
        if apt.date == today.isoformat():
            hhmm, minutes = parse_appointment_time(apt.time)
            today_items.append(
                {
                    "id": apt.id,
                    "title": apt.title or "Appointment",
                    "who": apt.caller_name,
                    "phone": apt.caller_phone or "",
                    "time": hhmm,
                    "minutes": minutes,
                    "duration_min": apt.duration or 30,
                    "agent": apt.agent_name or "Voice Agent",
                    "status": (apt.status or "confirmed").lower(),
                    "source": apt.source or "Voice Agent",
                }
            )
    today_items.sort(key=lambda m: (m["minutes"] is None, m["minutes"] or 0))
    week = [
        {
            "date": (today + timedelta(days=i)).isoformat(),
            "count": by_day.get((today + timedelta(days=i)).isoformat(), 0),
        }
        for i in range(week_days)
    ]
    return {"today": today_items, "week": week}


def _activity(
    rows: list[dict[str, Any]],
    workflow_names: dict[int, str],
    new_people: list[dict[str, Any]],
    people_label: str,
) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for r in rows[:5]:
        running = r["state"] == "running"
        duration = float(r["duration"] or 0)
        outcome = _clean(r["disposition"]) or "UNKNOWN"
        events.append(
            {
                "id": f"run-{r['id']}",
                "text": "Call in progress" if running else "Call completed",
                "detail": (
                    f"{workflow_names.get(r['workflow_id'], r['name'])}"
                    + ("" if running else f" • {int(duration // 60)}:{int(duration % 60):02d} • {outcome}")
                ),
                "time": _as_utc(r["created_at"]),
                "tone": "info" if running else ("success" if r["is_completed"] else "warning"),
            }
        )
    for p in new_people[:3]:
        events.append(
            {
                "id": f"person-{p['id']}",
                "text": f"New {people_label}",
                "detail": p["name"],
                "time": _as_utc(p["created_at"]),
                "tone": "success",
            }
        )
    events.sort(key=lambda e: e["time"], reverse=True)
    return events[:MAX_ACTIVITY]


def build_overview(
    *,
    role: Role,
    rows: list[dict[str, Any]],
    workflows: list[dict[str, Any]],
    clients: list[dict[str, Any]],
    partners: list[dict[str, Any]],
    appointments: list[Any],
    days: int,
    now: datetime | None = None,
    tz_offset_minutes: int = 0,
    active_calls: int | None = None,
    capacity: int | None = None,
    plan: dict[str, Any] | None = None,
    plan_used_minutes: float | None = None,
) -> dict[str, Any]:
    """Assemble the Overview payload for one role's scope."""
    now = _as_utc(now or datetime.now(timezone.utc))
    offset = timedelta(minutes=tz_offset_minutes)
    period_start = now - timedelta(days=days)

    analytics = build_workflow_analytics(
        rows, days=days, now=now, tz_offset_minutes=tz_offset_minutes
    )
    current = [r for r in rows if _as_utc(r["created_at"]) >= period_start]
    workflow_names = {w["id"]: w["name"] for w in workflows}

    # Calls still marked running, ignoring runs that never closed (stale).
    live_runs = [
        r
        for r in current
        if r["state"] == "running"
        and now - _as_utc(r["created_at"]) < STALE_RUNNING_AFTER
    ]
    if active_calls is None:
        active_calls = len(live_runs)

    # --- leaders: agents (client) / clients (partner) / partners (super) -----
    leaders: list[dict[str, Any]] = []
    leaders_kind: str
    if role == "client":
        leaders_kind = "agent"
        stats = _group(current, "workflow_id")
        live_ids = {r["workflow_id"] for r in live_runs}
        for w in workflows:
            status = (
                "paused"
                if w["status"] != "active"
                else ("live" if w["id"] in live_ids else "idle")
            )
            leaders.append(
                {"id": w["id"], "name": w["name"], "subtitle": None, "status": status, **_entity(stats.get(w["id"]))}
            )
    elif role == "partner":
        leaders_kind = "client"
        stats = _group(current, "owner_user_id")
        agents_per_user: dict[int, int] = defaultdict(int)
        for w in workflows:
            if w["status"] == "active" and w["user_id"] is not None:
                agents_per_user[w["user_id"]] += 1
        for c in clients:
            leaders.append(
                {
                    "id": c["id"],
                    "name": c["name"],
                    "subtitle": c["email"],
                    "agents": agents_per_user.get(c["id"], 0),
                    **_entity(stats.get(c["id"])),
                }
            )
    else:
        leaders_kind = "partner"
        stats = _group(current, "owner_org_id")
        clients_per_org: dict[int, int] = defaultdict(int)
        for c in clients:
            if c["organization_id"] is not None:
                clients_per_org[c["organization_id"]] += 1
        for p in partners:
            leaders.append(
                {
                    "id": p["id"],
                    "name": p["name"],
                    "subtitle": p["email"],
                    "clients": clients_per_org.get(p["id"], 0),
                    **_entity(stats.get(p["id"])),
                }
            )
    leaders.sort(key=lambda x: (-x["calls"], x["name"].lower()))

    month_ago = now - timedelta(days=30)
    counts: dict[str, int] = {}
    if role == "client":
        counts["agents"] = sum(1 for w in workflows if w["status"] == "active")
    else:
        counts["clients"] = len(clients)
        counts["new_clients_30d"] = sum(
            1 for c in clients if _as_utc(c["created_at"]) >= month_ago
        )
        if role == "superadmin":
            counts["partners"] = len(partners)
            counts["new_partners_30d"] = sum(
                1 for p in partners if _as_utc(p["created_at"]) >= month_ago
            )

    plan_payload = None
    if plan is not None:
        plan_payload = {
            "name": plan["plan_name"],
            "status": plan["status"],
            "included_minutes": plan["included_minutes"],
            "used_minutes": plan_used_minutes or 0.0,
            "period_end": plan["period_end"],
        }

    new_people = clients if role != "client" else []
    people_label = "client"
    if role == "superadmin":
        new_people = sorted(
            [*clients, *partners], key=lambda p: _as_utc(p["created_at"]), reverse=True
        )
        people_label = "account"

    return {
        "role": role,
        "days": days,
        "generated_at": now,
        "kpis": {**analytics["kpis"], "active_now": len(live_runs)},
        "previous": analytics["previous"],
        "daily": analytics["daily"],
        "hourly_today": _hourly_today(current, now, offset),
        "dispositions": analytics["dispositions"],
        "active_calls": {"current": active_calls, "capacity": capacity},
        "counts": counts,
        "leaders_kind": leaders_kind,
        "leaders": leaders[:MAX_LEADERS],
        "plan": plan_payload,
        "agenda": _agenda(appointments, (now + offset).date()),
        "activity": _activity(rows, workflow_names, new_people, people_label),
    }
