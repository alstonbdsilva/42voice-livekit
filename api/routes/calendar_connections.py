"""Connect a user's own external calendar (Google or Microsoft Outlook).

Flow: the signed-in user asks for a consent URL (POST /<provider>/connect), the
provider redirects the browser to /<provider>/callback, which stores the
encrypted tokens and sends the browser back to Settings > Calendar Connections.

A user may connect both providers. Bookings go to every connected calendar
(just the one if only one is connected) and busy times in any of them block a
slot. Each connection is independent: disconnecting one leaves the other.
"""

from dataclasses import dataclass
from typing import Any, Optional
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import RedirectResponse
from loguru import logger
from pydantic import BaseModel

from api.constants import (
    GOOGLE_OAUTH_REDIRECT_URI,
    MICROSOFT_OAUTH_REDIRECT_URI,
    UI_APP_URL,
)
from api.db import db_client
from api.db.models import UserModel
from api.services.auth.depends import get_user
from api.services.billing.access import require_billing_write
from api.services.calendar import google_calendar as gcal
from api.services.calendar import microsoft_calendar as mscal
from api.services.calendar.sync import get_calendar_handle, run_connection_test
from api.utils.token_crypto import decrypt_token, encrypt_token

router = APIRouter(prefix="/calendar-connections", tags=["calendar-connections"])


class GoogleConnectionStatus(BaseModel):
    configured: bool
    connected: bool
    # "active" | "needs_reconnect" | None (not connected)
    status: Optional[str] = None
    account_email: Optional[str] = None
    calendar_id: Optional[str] = None
    calendar_name: Optional[str] = None
    time_zone: Optional[str] = None
    last_error: Optional[str] = None
    # The URL that must be registered with the provider as the redirect URI.
    redirect_uri: str


class MicrosoftConnectionStatus(GoogleConnectionStatus):
    """Same shape as the Google status, for the Microsoft connection."""


class GoogleConnectResponse(BaseModel):
    auth_url: str


class GoogleCalendarItem(BaseModel):
    id: str
    name: str
    primary: bool = False
    time_zone: Optional[str] = None


class SelectCalendarRequest(BaseModel):
    calendar_id: str


@dataclass(frozen=True)
class _Provider:
    key: str
    label: str
    api: Any  # google_calendar or microsoft_calendar module
    redirect_uri: str


def _google() -> _Provider:
    return _Provider("google", "Google", gcal, GOOGLE_OAUTH_REDIRECT_URI)


def _microsoft() -> _Provider:
    return _Provider("microsoft", "Microsoft", mscal, MICROSOFT_OAUTH_REDIRECT_URI)


def _settings_url(provider: str, **params: str) -> str:
    query = urlencode({"tab": "calendar", "provider": provider, **params})
    return f"{UI_APP_URL.rstrip('/')}/settings?{query}"


def _require_configured(p: _Provider) -> None:
    if not p.api.is_configured():
        raise HTTPException(
            status_code=503,
            detail=f"{p.label} Calendar is not set up on this server yet. "
            f"Ask your administrator to add the {p.label} client ID and secret.",
        )


# --------------------------------------------------------------------------
# Shared behaviour
# --------------------------------------------------------------------------


async def _status(p: _Provider, user: UserModel) -> dict:
    conn = await db_client.get_calendar_connection(user.id, p.key)
    return dict(
        configured=p.api.is_configured(),
        connected=conn is not None,
        status=conn.status if conn else None,
        account_email=conn.account_email if conn else None,
        calendar_id=conn.calendar_id if conn else None,
        calendar_name=conn.calendar_name if conn else None,
        time_zone=conn.time_zone if conn else None,
        last_error=conn.last_error if conn else None,
        redirect_uri=p.redirect_uri,
    )


async def _connect(p: _Provider, user: UserModel) -> GoogleConnectResponse:
    _require_configured(p)
    state = p.api.create_state_token(user.id)
    return GoogleConnectResponse(auth_url=p.api.build_authorization_url(state))


async def _callback(
    p: _Provider, code: Optional[str], state: Optional[str], error: Optional[str]
) -> RedirectResponse:
    """The provider sends the browser here after consent. No login header exists
    on this request, so the signed ``state`` identifies the user."""

    def fail(reason: str) -> RedirectResponse:
        return RedirectResponse(_settings_url(p.key, calendar="error", reason=reason))

    if error:
        return fail(
            f"{p.label} access was not granted."
            if error in ("access_denied", "consent_required")
            else error
        )
    if not code or not state:
        return fail(f"The {p.label} response was incomplete. Please try again.")

    try:
        user_id = p.api.verify_state_token(state)
        user = await db_client.get_user_by_id(user_id)
        if user is None or getattr(user, "is_active", True) is False:
            return fail("This account cannot connect a calendar.")

        tokens = await p.api.exchange_code(code)
        existing = await db_client.get_calendar_connection(user_id, p.key)
        if not tokens.refresh_token and not (existing and existing.refresh_token_enc):
            return fail(
                f"{p.label} did not allow offline access. Remove 42Voice from "
                f"your {p.label} account permissions and connect again."
            )

        calendars = await p.api.list_calendars(tokens.access_token)
        if not calendars:
            return fail(f"No writable calendar was found on that {p.label} account.")
        chosen = calendars[0]  # primary first
        if existing and existing.account_email == tokens.email:
            # Reconnecting the same account: keep the calendar they picked.
            chosen = next(
                (c for c in calendars if c["id"] == existing.calendar_id), chosen
            )
        if p.key == "microsoft":
            time_zone = await mscal.get_mailbox_time_zone(tokens.access_token)
        else:
            time_zone = chosen["time_zone"]

        await db_client.upsert_calendar_connection(
            user_id=user_id,
            organization_id=user.selected_organization_id,
            account_email=tokens.email,
            access_token_enc=encrypt_token(tokens.access_token),
            refresh_token_enc=encrypt_token(tokens.refresh_token)
            if tokens.refresh_token
            else None,
            token_expires_at=tokens.expires_at,
            calendar_id=chosen["id"],
            calendar_name=chosen["name"],
            time_zone=time_zone,
            provider=p.key,
        )
    except gcal.GoogleCalendarError as exc:
        logger.warning(f"{p.label} calendar connect failed: {exc.message}")
        return fail(exc.message)
    except Exception as exc:
        logger.exception(f"Unexpected error connecting {p.label} Calendar: {exc}")
        return fail("Something went wrong while connecting. Please try again.")

    return RedirectResponse(_settings_url(p.key, calendar="connected"))


async def _calendars(p: _Provider, user: UserModel):
    handle = await get_calendar_handle(user.id, p.key)
    if handle is None:
        raise HTTPException(
            status_code=409,
            detail=f"{p.label} Calendar is not connected or needs to be reconnected.",
        )
    try:
        return await p.api.list_calendars(handle.access_token)
    except gcal.GoogleCalendarError as exc:
        raise HTTPException(status_code=502, detail=exc.message)


async def _select_calendar(p: _Provider, request: SelectCalendarRequest, user: UserModel):
    """Choose which of the user's calendars receives the bookings."""
    handle = await get_calendar_handle(user.id, p.key)
    if handle is None:
        raise HTTPException(
            status_code=409,
            detail=f"{p.label} Calendar is not connected or needs to be reconnected.",
        )
    try:
        calendars = await p.api.list_calendars(handle.access_token)
    except gcal.GoogleCalendarError as exc:
        raise HTTPException(status_code=502, detail=exc.message)
    chosen = next((c for c in calendars if c["id"] == request.calendar_id), None)
    if chosen is None:
        raise HTTPException(status_code=404, detail="That calendar was not found.")
    await db_client.set_calendar_selection(
        user.id,
        calendar_id=chosen["id"],
        # Microsoft calendars carry no zone of their own: keep the mailbox zone.
        calendar_name=chosen["name"],
        time_zone=chosen["time_zone"] or handle.time_zone,
        provider=p.key,
    )
    return await _status(p, user)


async def _test(p: _Provider, user: UserModel):
    """Create and delete a throw-away event to confirm bookings can be written."""
    try:
        await run_connection_test(user.id, p.key)
    except gcal.GoogleCalendarError as exc:
        raise HTTPException(status_code=502 if not exc.reauth else 409, detail=exc.message)
    return {"success": True, "message": "Connection works. A test event was created and removed."}


async def _disconnect(p: _Provider, user: UserModel):
    """Forget the connection and ask the provider to drop the grant (if it can)."""
    conn = await db_client.get_calendar_connection(user.id, p.key)
    if conn is not None:
        token = decrypt_token(conn.refresh_token_enc) if conn.refresh_token_enc else None
        if token:
            await p.api.revoke_token(token)
        await db_client.delete_calendar_connection(user.id, p.key)
    return {"success": True}


# --------------------------------------------------------------------------
# Google
# --------------------------------------------------------------------------


@router.get("/google/status", response_model=GoogleConnectionStatus)
async def google_status(user: UserModel = Depends(get_user)) -> GoogleConnectionStatus:
    return GoogleConnectionStatus(**await _status(_google(), user))


@router.post("/google/connect", response_model=GoogleConnectResponse, dependencies=[Depends(require_billing_write)])
async def google_connect(user: UserModel = Depends(get_user)) -> GoogleConnectResponse:
    """Return the Google consent URL for the signed-in user."""
    return await _connect(_google(), user)


@router.get("/google/callback")
async def google_callback(
    code: Optional[str] = Query(default=None),
    state: Optional[str] = Query(default=None),
    error: Optional[str] = Query(default=None),
) -> RedirectResponse:
    return await _callback(_google(), code, state, error)


@router.get("/google/calendars", response_model=list[GoogleCalendarItem])
async def google_calendars(user: UserModel = Depends(get_user)):
    return await _calendars(_google(), user)


@router.put("/google/calendar", response_model=GoogleConnectionStatus, dependencies=[Depends(require_billing_write)])
async def google_select_calendar(
    request: SelectCalendarRequest, user: UserModel = Depends(get_user)
):
    return GoogleConnectionStatus(**await _select_calendar(_google(), request, user))


@router.post("/google/test")
async def google_test(user: UserModel = Depends(get_user)):
    return await _test(_google(), user)


@router.delete("/google")
async def google_disconnect(user: UserModel = Depends(get_user)):
    return await _disconnect(_google(), user)


# --------------------------------------------------------------------------
# Microsoft (Outlook / Microsoft 365)
# --------------------------------------------------------------------------


@router.get("/microsoft/status", response_model=MicrosoftConnectionStatus)
async def microsoft_status(
    user: UserModel = Depends(get_user),
) -> MicrosoftConnectionStatus:
    return MicrosoftConnectionStatus(**await _status(_microsoft(), user))


@router.post("/microsoft/connect", response_model=GoogleConnectResponse, dependencies=[Depends(require_billing_write)])
async def microsoft_connect(
    user: UserModel = Depends(get_user),
) -> GoogleConnectResponse:
    """Return the Microsoft consent URL for the signed-in user."""
    return await _connect(_microsoft(), user)


@router.get("/microsoft/callback")
async def microsoft_callback(
    code: Optional[str] = Query(default=None),
    state: Optional[str] = Query(default=None),
    error: Optional[str] = Query(default=None),
) -> RedirectResponse:
    return await _callback(_microsoft(), code, state, error)


@router.get("/microsoft/calendars", response_model=list[GoogleCalendarItem])
async def microsoft_calendars(user: UserModel = Depends(get_user)):
    return await _calendars(_microsoft(), user)


@router.put("/microsoft/calendar", response_model=MicrosoftConnectionStatus, dependencies=[Depends(require_billing_write)])
async def microsoft_select_calendar(
    request: SelectCalendarRequest, user: UserModel = Depends(get_user)
):
    return MicrosoftConnectionStatus(**await _select_calendar(_microsoft(), request, user))


@router.post("/microsoft/test")
async def microsoft_test(user: UserModel = Depends(get_user)):
    return await _test(_microsoft(), user)


@router.delete("/microsoft")
async def microsoft_disconnect(user: UserModel = Depends(get_user)):
    return await _disconnect(_microsoft(), user)
