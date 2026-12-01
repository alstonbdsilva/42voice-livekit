"""Thin Google Calendar / OAuth client (plain REST over httpx).

Only talks to Google. Storing tokens, choosing whose calendar to use and
deciding when to sync live in ``api/services/calendar/sync.py``.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt

from api.constants import (
    GOOGLE_CLIENT_ID,
    GOOGLE_CLIENT_SECRET,
    GOOGLE_OAUTH_REDIRECT_URI,
    OSS_JWT_SECRET,
)

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API_BASE = "https://www.googleapis.com/calendar/v3"

# Least access that covers the feature: create/edit our own events, see
# free/busy, and list the user's calendars so they can pick one.
SCOPES = [
    "openid",
    "email",
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/calendar.freebusy",
    "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
]

STATE_PURPOSE = "google_calendar_connect"
STATE_MINUTES = 10


class GoogleCalendarError(Exception):
    """A failed Google call. ``reauth`` means the user must connect again."""

    def __init__(
        self, message: str, *, status: int | None = None, reauth: bool = False
    ):
        super().__init__(message)
        self.message = message
        self.status = status
        self.reauth = reauth


@dataclass
class TokenSet:
    access_token: str
    refresh_token: str | None
    expires_at: datetime
    email: str | None = None


def is_configured() -> bool:
    return bool(GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET)


def _new_client() -> httpx.AsyncClient:
    # A function so tests can swap in a client with a mocked transport.
    return httpx.AsyncClient(timeout=httpx.Timeout(10.0))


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
        "client_id": GOOGLE_CLIENT_ID,
        "redirect_uri": GOOGLE_OAUTH_REDIRECT_URI,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        # offline + consent => Google always returns a refresh token.
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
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
    # invalid_grant = refresh token revoked / expired: user must reconnect.
    return GoogleCalendarError(
        desc or code or f"Google token request failed ({resp.status_code})",
        status=resp.status_code,
        reauth=code == "invalid_grant",
    )


def _tokens_from_response(data: dict[str, Any]) -> TokenSet:
    email = None
    id_token = data.get("id_token")
    if id_token:
        try:
            # Received straight from Google's token endpoint over TLS.
            claims = jwt.decode(id_token, options={"verify_signature": False})
            email = claims.get("email")
        except jwt.PyJWTError:
            email = None
    return TokenSet(
        access_token=data["access_token"],
        refresh_token=data.get("refresh_token"),
        expires_at=datetime.now(UTC) + timedelta(seconds=int(data.get("expires_in", 3600))),
        email=email,
    )


async def exchange_code(code: str) -> TokenSet:
    async with _new_client() as client:
        resp = await client.post(
            TOKEN_URL,
            data={
                "code": code,
                "client_id": GOOGLE_CLIENT_ID,
                "client_secret": GOOGLE_CLIENT_SECRET,
                "redirect_uri": GOOGLE_OAUTH_REDIRECT_URI,
                "grant_type": "authorization_code",
            },
        )
    if resp.status_code != 200:
        raise _token_error(resp)
    return _tokens_from_response(resp.json())


async def refresh_access_token(refresh_token: str) -> TokenSet:
    async with _new_client() as client:
        resp = await client.post(
            TOKEN_URL,
            data={
                "refresh_token": refresh_token,
                "client_id": GOOGLE_CLIENT_ID,
                "client_secret": GOOGLE_CLIENT_SECRET,
                "grant_type": "refresh_token",
            },
        )
    if resp.status_code != 200:
        raise _token_error(resp)
    return _tokens_from_response(resp.json())


async def revoke_token(token: str) -> None:
    """Best effort: tell Google to drop this grant. Never raises."""
    try:
        async with _new_client() as client:
            await client.post(REVOKE_URL, data={"token": token})
    except httpx.HTTPError:
        pass


# --------------------------------------------------------------------------
# Calendar API
# --------------------------------------------------------------------------


async def _call(
    method: str,
    path: str,
    access_token: str,
    *,
    json: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
    ok_statuses: tuple[int, ...] = (200,),
) -> dict[str, Any]:
    try:
        async with _new_client() as client:
            resp = await client.request(
                method,
                f"{API_BASE}{path}",
                headers={"Authorization": f"Bearer {access_token}"},
                json=json,
                params=params,
            )
    except httpx.HTTPError as exc:
        raise GoogleCalendarError(f"Could not reach Google Calendar: {exc}")

    if resp.status_code in ok_statuses:
        if resp.status_code == 204 or not resp.content:
            return {}
        return resp.json()

    message = f"Google Calendar error ({resp.status_code})"
    try:
        err = resp.json().get("error", {})
        if isinstance(err, dict) and err.get("message"):
            message = err["message"]
    except ValueError:
        pass
    # 401 = token no longer valid; 403 insufficient scopes = user must consent again.
    reauth = resp.status_code == 401 or (
        resp.status_code == 403 and "insufficient" in message.lower()
    )
    raise GoogleCalendarError(message, status=resp.status_code, reauth=reauth)


async def list_calendars(access_token: str) -> list[dict[str, Any]]:
    """Calendars the user can write to, primary first."""
    data = await _call(
        "GET",
        "/users/me/calendarList",
        access_token,
        params={"minAccessRole": "writer", "maxResults": 100},
    )
    items = [
        {
            "id": c["id"],
            "name": c.get("summaryOverride") or c.get("summary") or c["id"],
            "primary": bool(c.get("primary")),
            "time_zone": c.get("timeZone"),
        }
        for c in data.get("items", [])
    ]
    items.sort(key=lambda c: (not c["primary"], c["name"].lower()))
    return items


def _parse_google_dt(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


async def get_busy_periods(
    access_token: str, calendar_id: str, start: datetime, end: datetime
) -> list[tuple[datetime, datetime]]:
    data = await _call(
        "POST",
        "/freeBusy",
        access_token,
        json={
            "timeMin": start.isoformat(),
            "timeMax": end.isoformat(),
            "items": [{"id": calendar_id}],
        },
    )
    calendars = data.get("calendars", {})
    entry = calendars.get(calendar_id) or next(iter(calendars.values()), {})
    return [
        (_parse_google_dt(b["start"]), _parse_google_dt(b["end"]))
        for b in entry.get("busy", [])
    ]


def _event_path(calendar_id: str, event_id: str | None = None) -> str:
    from urllib.parse import quote

    base = f"/calendars/{quote(calendar_id, safe='')}/events"
    return f"{base}/{quote(event_id, safe='')}" if event_id else base


async def create_event(
    access_token: str, calendar_id: str, body: dict[str, Any]
) -> dict[str, Any]:
    return await _call("POST", _event_path(calendar_id), access_token, json=body)


async def update_event(
    access_token: str, calendar_id: str, event_id: str, body: dict[str, Any]
) -> dict[str, Any]:
    return await _call(
        "PATCH", _event_path(calendar_id, event_id), access_token, json=body
    )


async def delete_event(access_token: str, calendar_id: str, event_id: str) -> None:
    """Delete an event. Already gone (404/410) counts as success."""
    await _call(
        "DELETE",
        _event_path(calendar_id, event_id),
        access_token,
        ok_statuses=(200, 204, 404, 410),
    )
