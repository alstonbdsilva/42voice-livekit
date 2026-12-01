"""Keeps a user's connected calendars (Google, Microsoft) in step with their bookings.

Rules:
  * Our own database is always the source of truth. A booking is saved first;
    the external calendars are best effort, so a calendar problem never fails
    a booking.
  * Only users who connected a calendar are touched. A user with both Google
    and Microsoft connected gets the booking in both; with one, only that one.
  * Every function here swallows provider errors and records them on the
    appointment (``<provider>_sync_status`` / ``<provider>_sync_error``).
"""

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Optional

from loguru import logger

from api.db import db_client
from api.services.calendar import google_calendar as gcal
from api.services.calendar import microsoft_calendar as mscal
from api.services.calendar.scheduling import (
    build_event_body,
    find_conflict,
    overlaps,
    parse_slot,
    resolve_timezone,
    slot_end,
)
from api.utils.token_crypto import decrypt_token, encrypt_token

# Refresh a little before the token really expires.
_REFRESH_MARGIN = timedelta(seconds=60)

# A user has at most one provider connected at a time (enforced when connecting).
PROVIDERS = ("google", "microsoft")


def provider_module(provider: str):
    """The client module for a provider (both expose the same functions)."""
    return mscal if provider == "microsoft" else gcal


@dataclass
class CalendarHandle:
    """A usable connection: valid access token plus where to write."""

    connection_id: int
    access_token: str
    calendar_id: str
    time_zone: str
    provider: str = "google"


@dataclass
class SlotCheck:
    free: bool
    reason: Optional[str] = None  # "database" | "google" (the connected calendar)


def _api(handle: CalendarHandle):
    return provider_module(handle.provider)


async def _handle_for(user_id: int, provider: str) -> Optional[CalendarHandle]:
    api = provider_module(provider)
    if not api.is_configured():
        return None
    conn = await db_client.get_calendar_connection(user_id, provider)
    if conn is None or conn.status != "active" or not conn.refresh_token_enc:
        return None

    tz = conn.time_zone or "UTC"
    expires = conn.token_expires_at
    if expires is not None and expires.tzinfo is None:
        expires = expires.replace(tzinfo=UTC)
    if conn.access_token_enc and expires and expires - _REFRESH_MARGIN > datetime.now(UTC):
        token = decrypt_token(conn.access_token_enc)
        if token:
            return CalendarHandle(conn.id, token, conn.calendar_id, tz, provider)

    refresh_token = decrypt_token(conn.refresh_token_enc)
    if not refresh_token:
        await db_client.set_calendar_status(
            conn.id, "needs_reconnect", "Stored credentials could not be read."
        )
        return None
    try:
        tokens = await api.refresh_access_token(refresh_token)
    except gcal.GoogleCalendarError as exc:
        logger.warning(
            f"{provider} token refresh failed for user {user_id}: {exc.message}"
        )
        if exc.reauth:
            await db_client.set_calendar_status(conn.id, "needs_reconnect", exc.message)
        return None
    await db_client.update_calendar_tokens(
        conn.id,
        access_token_enc=encrypt_token(tokens.access_token),
        token_expires_at=tokens.expires_at,
        refresh_token_enc=encrypt_token(tokens.refresh_token)
        if tokens.refresh_token
        else None,
    )
    return CalendarHandle(conn.id, tokens.access_token, conn.calendar_id, tz, provider)


async def get_calendar_handle(
    user_id: Optional[int], provider: Optional[str] = None
) -> Optional[CalendarHandle]:
    """Valid calendar access for this user, or None (not connected / needs reconnect).

    Without ``provider`` the user's connected provider is used.
    """
    if not user_id:
        return None
    for name in (provider,) if provider else PROVIDERS:
        handle = await _handle_for(user_id, name)
        if handle is not None:
            return handle
    return None


def _event_id(apt: Any, provider: str) -> Optional[str]:
    """The id of this booking's mirror in the given provider's calendar."""
    attr = "microsoft_event_id" if provider == "microsoft" else "google_event_id"
    return getattr(apt, attr, None)


def _sync_kwargs(handle: CalendarHandle) -> dict:
    # Google keeps the original column names; Microsoft names its provider.
    return {"provider": "microsoft"} if handle.provider == "microsoft" else {}


async def get_calendar_handles(user_id: Optional[int]) -> list[CalendarHandle]:
    """Every calendar this user has connected that can be used right now.

    A user may connect Google and Microsoft at the same time; bookings go to
    each connected one, and a user with just one gets just that one.
    """
    if not user_id:
        return []
    found = []
    for name in PROVIDERS:
        handle = await get_calendar_handle(user_id, name)
        if handle is not None and handle.provider == name:
            found.append(handle)
    return found


async def _record_failure(
    handle: CalendarHandle, apt: Any, exc: gcal.GoogleCalendarError
) -> None:
    logger.warning(
        f"{handle.provider} calendar sync failed for appointment {apt.id} "
        f"(user {apt.user_id}): {exc.message}"
    )
    if exc.reauth:
        await db_client.set_calendar_status(
            handle.connection_id, "needs_reconnect", exc.message
        )
    await db_client.set_appointment_google_sync(
        apt.id,
        event_id=_event_id(apt, handle.provider),
        status="failed",
        error=exc.message,
        **_sync_kwargs(handle),
    )


async def _is_busy(
    handle: CalendarHandle,
    user_id: int,
    date_str: str,
    time_str: str,
    duration_min: Optional[int],
) -> bool:
    start = parse_slot(date_str, time_str, handle.time_zone)
    if start is None:
        return False
    end = slot_end(start, duration_min)
    try:
        busy = await _api(handle).get_busy_periods(
            handle.access_token, handle.calendar_id, start, end
        )
    except gcal.GoogleCalendarError as exc:
        # Can't tell: don't turn a calendar problem into a refused booking.
        logger.warning(
            f"{handle.provider} free/busy check failed for user {user_id}: {exc.message}"
        )
        if exc.reauth:
            await db_client.set_calendar_status(
                handle.connection_id, "needs_reconnect", exc.message
            )
        return False
    return any(overlaps(start, end, b_start, b_end) for b_start, b_end in busy)


async def check_slot_free(
    user_id: int,
    date_str: str,
    time_str: str,
    duration_min: Optional[int] = None,
) -> SlotCheck:
    """Is this time free for the user? Checks our bookings and every calendar
    they connected (busy in any one of them means not free)."""
    existing = await db_client.list_user_appointments_on_date(user_id, date_str)
    if find_conflict(existing, date_str, time_str, duration_min) is not None:
        return SlotCheck(False, "database")

    handles = await get_calendar_handles(user_id)
    results = await asyncio.gather(
        *(_is_busy(h, user_id, date_str, time_str, duration_min) for h in handles)
    )
    for handle, busy in zip(handles, results):
        if busy:
            return SlotCheck(False, handle.provider)
    return SlotCheck(True)


async def _sync_one(handle: CalendarHandle, apt: Any) -> str:
    """Make one connected calendar match this appointment: "synced" or "failed"."""
    api = _api(handle)
    extra = _sync_kwargs(handle)
    existing_id = _event_id(apt, handle.provider)
    try:
        if (apt.status or "").lower() == "cancelled":
            if existing_id:
                await api.delete_event(handle.access_token, handle.calendar_id, existing_id)
            await db_client.set_appointment_google_sync(
                apt.id, event_id=None, status="synced", **extra
            )
            return "synced"

        start = parse_slot(apt.date, apt.time, handle.time_zone)
        if start is None:
            await db_client.set_appointment_google_sync(
                apt.id,
                event_id=existing_id,
                status="failed",
                error="Could not read the appointment date/time.",
                **extra,
            )
            return "failed"
        body = (
            mscal.build_event_body(apt, start, handle.time_zone)
            if handle.provider == "microsoft"
            else build_event_body(apt, start, handle.time_zone)
        )

        event_id = existing_id
        if event_id:
            try:
                await api.update_event(
                    handle.access_token, handle.calendar_id, event_id, body
                )
            except gcal.GoogleCalendarError as exc:
                if exc.status not in (404, 410):
                    raise
                event_id = None  # deleted in the calendar: create it again
        if not event_id:
            event = await api.create_event(handle.access_token, handle.calendar_id, body)
            event_id = event.get("id")
        await db_client.set_appointment_google_sync(
            apt.id, event_id=event_id, status="synced", **extra
        )
        return "synced"
    except gcal.GoogleCalendarError as exc:
        await _record_failure(handle, apt, exc)
        return "failed"
    except Exception as exc:  # never break a booking because of a calendar
        logger.exception(
            f"Unexpected {handle.provider} sync error for appointment {apt.id}: {exc}"
        )
        await db_client.set_appointment_google_sync(
            apt.id,
            event_id=existing_id,
            status="failed",
            error="Unexpected sync error",
            **extra,
        )
        return "failed"


async def sync_appointment(apt: Any) -> str:
    """Make every calendar the owner connected match this appointment.

    Returns "synced" (all connected calendars match), "failed" (at least one
    did not) or "skipped" (the owner has no usable connection).
    """
    handles = await get_calendar_handles(getattr(apt, "user_id", None))
    if not handles:
        return "skipped"
    results = await asyncio.gather(*(_sync_one(h, apt) for h in handles))
    return "failed" if "failed" in results else "synced"


async def _remove_one(handle: CalendarHandle, apt: Any, event_id: str) -> None:
    try:
        await _api(handle).delete_event(handle.access_token, handle.calendar_id, event_id)
    except gcal.GoogleCalendarError as exc:
        logger.warning(
            f"Could not remove {handle.provider} event for appointment {apt.id}: {exc.message}"
        )
        if exc.reauth:
            await db_client.set_calendar_status(
                handle.connection_id, "needs_reconnect", exc.message
            )


async def remove_appointment_from_google(apt: Any) -> None:
    """Delete the mirrored events (used when the booking is deleted). Best effort.

    (Named for Google, the first provider; it covers every connected calendar.)
    """
    if not any(_event_id(apt, name) for name in PROVIDERS):
        return
    handles = await get_calendar_handles(getattr(apt, "user_id", None))
    await asyncio.gather(
        *(
            _remove_one(h, apt, event_id)
            for h in handles
            if (event_id := _event_id(apt, h.provider))
        )
    )


async def run_connection_test(user_id: int, provider: Optional[str] = None) -> None:
    """Create and immediately delete an event to prove write access works."""
    handle = await get_calendar_handle(user_id, provider)
    if handle is None:
        raise gcal.GoogleCalendarError(
            "The calendar is not connected or needs to be reconnected.",
            reauth=True,
        )
    api = _api(handle)
    tz = resolve_timezone(handle.time_zone)
    start = datetime.now(tz).replace(second=0, microsecond=0) + timedelta(days=1)
    if handle.provider == "microsoft":
        body = mscal.build_test_event_body(start, handle.time_zone)
        event = await api.create_event(handle.access_token, handle.calendar_id, body)
        if event.get("id"):
            await api.delete_event(handle.access_token, handle.calendar_id, event["id"])
        return
    body = {
        "summary": "42Voice connection test (safe to ignore)",
        "start": {
            "dateTime": start.replace(tzinfo=None).isoformat(),
            "timeZone": handle.time_zone,
        },
        "end": {
            "dateTime": (start + timedelta(minutes=15)).replace(tzinfo=None).isoformat(),
            "timeZone": handle.time_zone,
        },
    }
    event = await gcal.create_event(handle.access_token, handle.calendar_id, body)
    if event.get("id"):
        await gcal.delete_event(handle.access_token, handle.calendar_id, event["id"])
