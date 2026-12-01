"""Thin Microsoft (Outlook / Microsoft 365) calendar client over Microsoft Graph.

Mirrors ``google_calendar.py`` so ``sync.py`` can use either one. It only talks
to Microsoft; storing tokens and deciding when to sync live in ``sync.py``.

Errors reuse ``GoogleCalendarError`` (the shared "calendar provider call
failed" type) so the sync code has a single exception to catch.
"""

import re
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

import httpx
import jwt

from api.constants import (
    MICROSOFT_CLIENT_ID,
    MICROSOFT_CLIENT_SECRET,
    MICROSOFT_OAUTH_REDIRECT_URI,
    MICROSOFT_TENANT,
    OSS_JWT_SECRET,
)
from api.services.calendar.google_calendar import GoogleCalendarError, TokenSet

# "common" lets both work/school and personal Microsoft accounts sign in.
_AUTHORITY = f"https://login.microsoftonline.com/{MICROSOFT_TENANT}/oauth2/v2.0"
AUTH_URL = f"{_AUTHORITY}/authorize"
TOKEN_URL = f"{_AUTHORITY}/token"
API_BASE = "https://graph.microsoft.com/v1.0"

# Least access that covers the feature: read/write the user's calendars (there
# is no narrower "events only" scope), read their time zone, and stay signed in.
SCOPES = [
    "openid",
    "email",
    "profile",
    "offline_access",
    "Calendars.ReadWrite",
    "MailboxSettings.Read",
]

STATE_PURPOSE = "microsoft_calendar_connect"
STATE_MINUTES = 10

# Graph reports the mailbox zone as a Windows name; our scheduling uses IANA.
_WINDOWS_TO_IANA = {
    "UTC": "UTC",
    "India Standard Time": "Asia/Kolkata",
    "Sri Lanka Standard Time": "Asia/Colombo",
    "Nepal Standard Time": "Asia/Kathmandu",
    "Bangladesh Standard Time": "Asia/Dhaka",
    "Pakistan Standard Time": "Asia/Karachi",
    "Arabian Standard Time": "Asia/Dubai",
    "Arab Standard Time": "Asia/Riyadh",
    "Arabic Standard Time": "Asia/Baghdad",
    "Iran Standard Time": "Asia/Tehran",
    "Israel Standard Time": "Asia/Jerusalem",
    "SE Asia Standard Time": "Asia/Bangkok",
    "Singapore Standard Time": "Asia/Singapore",
    "Malay Peninsula Standard Time": "Asia/Kuala_Lumpur",
    "Myanmar Standard Time": "Asia/Yangon",
    "China Standard Time": "Asia/Shanghai",
    "Taipei Standard Time": "Asia/Taipei",
    "Tokyo Standard Time": "Asia/Tokyo",
    "Korea Standard Time": "Asia/Seoul",
    "W. Australia Standard Time": "Australia/Perth",
    "AUS Eastern Standard Time": "Australia/Sydney",
    "E. Australia Standard Time": "Australia/Brisbane",
    "Cen. Australia Standard Time": "Australia/Adelaide",
    "New Zealand Standard Time": "Pacific/Auckland",
    "GMT Standard Time": "Europe/London",
    "Greenwich Standard Time": "Atlantic/Reykjavik",
    "W. Europe Standard Time": "Europe/Berlin",
    "Central Europe Standard Time": "Europe/Budapest",
    "Central European Standard Time": "Europe/Warsaw",
    "Romance Standard Time": "Europe/Paris",
    "GTB Standard Time": "Europe/Bucharest",
    "FLE Standard Time": "Europe/Kiev",
    "E. Europe Standard Time": "Europe/Chisinau",
    "Russian Standard Time": "Europe/Moscow",
    "Turkey Standard Time": "Europe/Istanbul",
    "Egypt Standard Time": "Africa/Cairo",
    "South Africa Standard Time": "Africa/Johannesburg",
    "W. Central Africa Standard Time": "Africa/Lagos",
    "E. Africa Standard Time": "Africa/Nairobi",
    "Eastern Standard Time": "America/New_York",
    "US Eastern Standard Time": "America/Indianapolis",
    "Central Standard Time": "America/Chicago",
    "Canada Central Standard Time": "America/Regina",
    "Mountain Standard Time": "America/Denver",
    "US Mountain Standard Time": "America/Phoenix",
    "Pacific Standard Time": "America/Los_Angeles",
    "Alaskan Standard Time": "America/Anchorage",
    "Hawaiian Standard Time": "Pacific/Honolulu",
    "Atlantic Standard Time": "America/Halifax",
    "Mexico Standard Time": "America/Mexico_City",
    "SA Pacific Standard Time": "America/Bogota",
    "E. South America Standard Time": "America/Sao_Paulo",
    "Argentina Standard Time": "America/Argentina/Buenos_Aires",
}

# Event statuses that do not block someone's time.
_NOT_BUSY = {"free", "workingelsewhere"}


def is_configured() -> bool:
    return bool(MICROSOFT_CLIENT_ID and MICROSOFT_CLIENT_SECRET)


def _new_client() -> httpx.AsyncClient:
    # A function so tests can swap in a client with a mocked transport.
    return httpx.AsyncClient(timeout=httpx.Timeout(10.0))


def to_iana_timezone(name: str | None) -> str:
    """IANA name for a mailbox time zone (Windows or IANA); UTC when unknown."""
    if not name:
        return "UTC"
    if name in _WINDOWS_TO_IANA:
        return _WINDOWS_TO_IANA[name]
    try:
        ZoneInfo(name)
        return name
    except Exception:
        return "UTC"


# --------------------------------------------------------------------------
# OAuth
# --------------------------------------------------------------------------


def create_state_token(user_id: int) -> str:
    """Signed, short-lived value that proves who started the connect flow."""
    payload = {
        "sub": str(user_id),
        "purpose": STATE_PURPOSE,
        "exp": datetime.now(UTC) + timedelta(minutes=STATE_MINUTES),
        "iat": datetime.now(UTC),
    }
    return jwt.encode(payload, OSS_JWT_SECRET, algorithm="HS256")


def verify_state_token(token: str) -> int:
    """Return the user id. Raises ``GoogleCalendarError`` if it is not valid."""
    try:
        payload = jwt.decode(token, OSS_JWT_SECRET, algorithms=["HS256"])
        if payload.get("purpose") != STATE_PURPOSE:
            raise ValueError("wrong purpose")
        return int(payload["sub"])
    except (jwt.PyJWTError, ValueError, KeyError):
        raise GoogleCalendarError("The connection request expired. Please try again.")


def build_authorization_url(state: str) -> str:
    params = {
        "client_id": MICROSOFT_CLIENT_ID,
        "response_type": "code",
        "redirect_uri": MICROSOFT_OAUTH_REDIRECT_URI,
        "response_mode": "query",
        "scope": " ".join(SCOPES),
        "prompt": "select_account",
        "state": state,
    }
    return f"{AUTH_URL}?{urlencode(params)}"


def _token_error(resp: httpx.Response) -> GoogleCalendarError:
    try:
        data = resp.json()
    except ValueError:
        data = {}
    code = data.get("error") if isinstance(data, dict) else None
    desc = data.get("error_description") if isinstance(data, dict) else None
    # Microsoft appends trace/correlation ids on later lines; keep the first.
    first_line = desc.splitlines()[0] if desc else None
    return GoogleCalendarError(
        first_line or code or f"Microsoft token request failed ({resp.status_code})",
        status=resp.status_code,
        reauth=code in ("invalid_grant", "interaction_required", "consent_required"),
    )


def _tokens_from_response(data: dict[str, Any]) -> TokenSet:
    email = None
    id_token = data.get("id_token")
    if id_token:
        try:
            # Received straight from Microsoft's token endpoint over TLS.
            claims = jwt.decode(id_token, options={"verify_signature": False})
            email = claims.get("email") or claims.get("preferred_username")
        except jwt.PyJWTError:
            email = None
    return TokenSet(
        access_token=data["access_token"],
        refresh_token=data.get("refresh_token"),
        expires_at=datetime.now(UTC) + timedelta(seconds=int(data.get("expires_in", 3600))),
        email=email,
    )


async def _token_request(form: dict[str, str]) -> TokenSet:
    async with _new_client() as client:
        resp = await client.post(
            TOKEN_URL,
            data={
                **form,
                "client_id": MICROSOFT_CLIENT_ID,
                "client_secret": MICROSOFT_CLIENT_SECRET,
                "scope": " ".join(SCOPES),
            },
        )
    if resp.status_code != 200:
        raise _token_error(resp)
    return _tokens_from_response(resp.json())


async def exchange_code(code: str) -> TokenSet:
    tokens = await _token_request(
        {
            "code": code,
            "redirect_uri": MICROSOFT_OAUTH_REDIRECT_URI,
            "grant_type": "authorization_code",
        }
    )
    if not tokens.email:
        try:
            tokens.email = await get_account_email(tokens.access_token)
        except GoogleCalendarError:
            pass
    return tokens


async def refresh_access_token(refresh_token: str) -> TokenSet:
    # Microsoft rotates refresh tokens: the new one must replace the old one.
    return await _token_request(
        {"refresh_token": refresh_token, "grant_type": "refresh_token"}
    )


async def revoke_token(token: str) -> None:
    """Microsoft has no token revocation endpoint for this flow; nothing to do.

    Kept so callers treat both providers the same. The user can remove the
    app at https://account.live.com/consent/Manage (or myapps.microsoft.com
    for work accounts).
    """
    return None


# --------------------------------------------------------------------------
# Graph API
# --------------------------------------------------------------------------


async def _call(
    method: str,
    path: str,
    access_token: str,
    *,
    json: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    ok_statuses: tuple[int, ...] = (200,),
) -> dict[str, Any]:
    try:
        async with _new_client() as client:
            resp = await client.request(
                method,
                f"{API_BASE}{path}",
                headers={"Authorization": f"Bearer {access_token}", **(headers or {})},
                json=json,
                params=params,
            )
    except httpx.HTTPError as exc:
        raise GoogleCalendarError(f"Could not reach Microsoft Calendar: {exc}")

    if resp.status_code in ok_statuses:
        if resp.status_code == 204 or not resp.content:
            return {}
        return resp.json()

    message = f"Microsoft Calendar error ({resp.status_code})"
    try:
        err = resp.json().get("error", {})
        if isinstance(err, dict) and err.get("message"):
            message = err["message"]
    except ValueError:
        pass
    # 401 = token no longer valid: the user must connect again.
    raise GoogleCalendarError(
        message, status=resp.status_code, reauth=resp.status_code == 401
    )


async def get_account_email(access_token: str) -> str | None:
    data = await _call(
        "GET", "/me", access_token, params={"$select": "mail,userPrincipalName"}
    )
    return data.get("mail") or data.get("userPrincipalName")


async def get_mailbox_time_zone(access_token: str) -> str:
    """IANA zone of the user's mailbox. UTC if it cannot be read."""
    try:
        data = await _call(
            "GET", "/me/mailboxSettings", access_token, params={"$select": "timeZone"}
        )
    except GoogleCalendarError:
        return "UTC"
    return to_iana_timezone(data.get("timeZone"))


async def list_calendars(access_token: str) -> list[dict[str, Any]]:
    """Calendars the user can write to, default first. Zone is set by the caller."""
    data = await _call(
        "GET",
        "/me/calendars",
        access_token,
        params={"$top": 100, "$select": "id,name,isDefaultCalendar,canEdit"},
    )
    items = [
        {
            "id": c["id"],
            "name": c.get("name") or c["id"],
            "primary": bool(c.get("isDefaultCalendar")),
            "time_zone": None,
        }
        for c in data.get("value", [])
        if c.get("canEdit", True)
    ]
    items.sort(key=lambda c: (not c["primary"], c["name"].lower()))
    return items


def _parse_graph_utc(value: str) -> datetime:
    """Graph returns e.g. ``2026-11-20T11:00:00.0000000`` (UTC, 7 fraction digits)."""
    trimmed = re.sub(r"(\.\d{6})\d+", r"\1", value.replace("Z", ""))
    return datetime.fromisoformat(trimmed).replace(tzinfo=UTC)


def _utc_param(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


async def get_busy_periods(
    access_token: str, calendar_id: str, start: datetime, end: datetime
) -> list[tuple[datetime, datetime]]:
    data = await _call(
        "GET",
        f"/me/calendars/{quote(calendar_id, safe='')}/calendarView",
        access_token,
        params={
            "startDateTime": _utc_param(start),
            "endDateTime": _utc_param(end),
            "$select": "start,end,showAs,isCancelled",
            "$top": 100,
        },
        headers={"Prefer": 'outlook.timezone="UTC"'},
    )
    busy = []
    for event in data.get("value", []):
        if event.get("isCancelled"):
            continue
        if (event.get("showAs") or "busy").lower() in _NOT_BUSY:
            continue
        busy.append(
            (
                _parse_graph_utc(event["start"]["dateTime"]),
                _parse_graph_utc(event["end"]["dateTime"]),
            )
        )
    return busy


def build_event_body(apt: Any, start: datetime, tz_name: str) -> dict[str, Any]:
    """Outlook event for an appointment (no attendees: no invites sent)."""
    from api.services.calendar.scheduling import slot_end

    end = slot_end(start, getattr(apt, "duration", None))
    subject = (getattr(apt, "title", None) or "").strip() or (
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
        "subject": subject,
        "body": {"contentType": "text", "content": "\n".join(lines)},
        "start": {"dateTime": start.replace(tzinfo=None).isoformat(), "timeZone": tz_name},
        "end": {"dateTime": end.replace(tzinfo=None).isoformat(), "timeZone": tz_name},
        "showAs": "busy",
    }


def build_test_event_body(start: datetime, tz_name: str) -> dict[str, Any]:
    return {
        "subject": "42Voice connection test (safe to ignore)",
        "start": {"dateTime": start.replace(tzinfo=None).isoformat(), "timeZone": tz_name},
        "end": {
            "dateTime": (start + timedelta(minutes=15)).replace(tzinfo=None).isoformat(),
            "timeZone": tz_name,
        },
    }


async def create_event(
    access_token: str, calendar_id: str, body: dict[str, Any]
) -> dict[str, Any]:
    return await _call(
        "POST",
        f"/me/calendars/{quote(calendar_id, safe='')}/events",
        access_token,
        json=body,
        ok_statuses=(200, 201),
    )


async def update_event(
    access_token: str, calendar_id: str, event_id: str, body: dict[str, Any]
) -> dict[str, Any]:
    # Events are addressed by id alone in Graph; calendar_id is kept for parity.
    return await _call(
        "PATCH", f"/me/events/{quote(event_id, safe='')}", access_token, json=body
    )


async def delete_event(access_token: str, calendar_id: str, event_id: str) -> None:
    """Delete an event. Already gone (404/410) counts as success."""
    await _call(
        "DELETE",
        f"/me/events/{quote(event_id, safe='')}",
        access_token,
        ok_statuses=(200, 204, 404, 410),
    )
