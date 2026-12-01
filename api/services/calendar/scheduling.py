"""Pure helpers for appointment times (no database, no network)."""

from datetime import date as date_type
from datetime import datetime, timedelta
from typing import Any, Iterable, Optional
from zoneinfo import ZoneInfo

from api.services.dashboard.overview import parse_appointment_time

DEFAULT_DURATION_MIN = 30


def resolve_timezone(name: Optional[str]) -> ZoneInfo:
    """The named zone, or UTC when it is missing or unknown."""
    try:
        return ZoneInfo(name) if name else ZoneInfo("UTC")
    except Exception:
        return ZoneInfo("UTC")


def parse_slot(
    date_str: Optional[str], time_str: Optional[str], tz_name: Optional[str]
) -> Optional[datetime]:
    """Start of an appointment as an aware datetime, or None if unreadable.

    ``date_str`` is YYYY-MM-DD; ``time_str`` is "11:00 AM", "3 pm" or "15:30".
    """
    try:
        day = date_type.fromisoformat((date_str or "").strip()[:10])
    except ValueError:
        return None
    _, minutes = parse_appointment_time(time_str)
    if minutes is None:
        return None
    start = datetime(day.year, day.month, day.day, tzinfo=resolve_timezone(tz_name))
    return start + timedelta(minutes=minutes)


def slot_end(start: datetime, duration_min: Optional[int]) -> datetime:
    return start + timedelta(minutes=duration_min or DEFAULT_DURATION_MIN)


def overlaps(
    start_a: datetime, end_a: datetime, start_b: datetime, end_b: datetime
) -> bool:
    """True when two half-open time ranges share any time."""
    return start_a < end_b and start_b < end_a


def find_conflict(
    existing: Iterable[Any],
    date_str: str,
    time_str: str,
    duration_min: Optional[int] = None,
    ignore_id: Optional[int] = None,
) -> Optional[Any]:
    """First booking on the same day whose time overlaps the requested one.

    Cancelled bookings don't block a slot. Rows with an unreadable time are
    skipped rather than blocking everything.
    """
    start = parse_slot(date_str, time_str, "UTC")
    if start is None:
        return None
    end = slot_end(start, duration_min)
    for apt in existing:
        if ignore_id is not None and getattr(apt, "id", None) == ignore_id:
            continue
        if (getattr(apt, "status", "") or "").lower() == "cancelled":
            continue
        other = parse_slot(getattr(apt, "date", None), getattr(apt, "time", None), "UTC")
        if other is None:
            continue
        if overlaps(start, end, other, slot_end(other, getattr(apt, "duration", None))):
            return apt
    return None


def build_event_body(apt: Any, start: datetime, tz_name: str) -> dict[str, Any]:
    """Google Calendar event for an appointment (no attendees: no invites sent)."""
    end = slot_end(start, getattr(apt, "duration", None))
    summary = (getattr(apt, "title", None) or "").strip() or (
        f"Appointment with {apt.caller_name}"
    )
    lines = [f"Booked by: {getattr(apt, 'source', None) or 'Voice Agent'} (42Voice)"]
    lines.append(f"Caller: {apt.caller_name}")
    if getattr(apt, "caller_phone", None):
        lines.append(f"Phone: {apt.caller_phone}")
    if getattr(apt, "caller_email", None):
        lines.append(f"Email: {apt.caller_email}")
    if getattr(apt, "notes", None):
        lines.append(f"Notes: {apt.notes}")
    if getattr(apt, "confirmation_id", None):
        lines.append(f"Confirmation: {apt.confirmation_id}")
    return {
        "summary": summary,
        "description": "\n".join(lines),
        "start": {"dateTime": start.replace(tzinfo=None).isoformat(), "timeZone": tz_name},
        "end": {"dateTime": end.replace(tzinfo=None).isoformat(), "timeZone": tz_name},
        "extendedProperties": {
            "private": {"voice42_appointment_uuid": str(apt.appointment_uuid)}
        },
    }
