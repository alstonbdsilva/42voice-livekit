"""Microsoft (Outlook) calendar connection: Graph client, sync routing, connect guard.

No network or database: Microsoft is replaced by an httpx MockTransport and the
DB client by mocks, like ``test_google_calendar.py``.
"""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import jwt
import pytest
from fastapi import HTTPException

from api.routes import calendar_connections as routes
from api.services.calendar import google_calendar as gcal
from api.services.calendar import microsoft_calendar as mscal
from api.services.calendar import sync
from api.services.calendar.scheduling import parse_slot


def apt(**kw):
    base = dict(
        id=1,
        appointment_uuid="uuid-1",
        confirmation_id="APT-123456",
        caller_name="Sneha",
        caller_phone="+91 99",
        caller_email="s@x.com",
        title="Site visit",
        date="2026-11-20",
        time="11:00 AM",
        duration=30,
        status="confirmed",
        notes="Bring ID",
        source="Voice Agent",
        organization_id=5,
        user_id=9,
        google_event_id=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


@pytest.fixture
def ms_creds():
    with (
        patch.object(mscal, "MICROSOFT_CLIENT_ID", "ms-client"),
        patch.object(mscal, "MICROSOFT_CLIENT_SECRET", "ms-secret"),
        patch.object(mscal, "MICROSOFT_OAUTH_REDIRECT_URI", "https://app.test/ms-cb"),
    ):
        yield


def mock_ms(handler):
    transport = httpx.MockTransport(handler)
    return patch.object(
        mscal, "_new_client", lambda: httpx.AsyncClient(transport=transport)
    )


# --------------------------------------------------------------------------
# OAuth
# --------------------------------------------------------------------------


def test_authorization_url_asks_for_calendar_scopes_and_refresh_token(ms_creds):
    url = mscal.build_authorization_url("STATE1")
    assert url.startswith("https://login.microsoftonline.com/")
    assert "client_id=ms-client" in url
    assert "state=STATE1" in url
    assert "offline_access" in url and "Calendars.ReadWrite" in url
    # Nothing beyond the calendar and the user's time zone.
    assert not any("Mail." in s or "Files." in s for s in mscal.SCOPES)


def test_state_tokens_are_not_interchangeable_between_providers():
    assert mscal.verify_state_token(mscal.create_state_token(7)) == 7
    with pytest.raises(gcal.GoogleCalendarError):
        gcal.verify_state_token(mscal.create_state_token(7))
    with pytest.raises(gcal.GoogleCalendarError):
        mscal.verify_state_token(gcal.create_state_token(7))
    with pytest.raises(gcal.GoogleCalendarError):
        mscal.verify_state_token("garbage")


async def test_exchange_code_reads_email_from_id_token(ms_creds):
    def handler(request: httpx.Request) -> httpx.Response:
        assert b"grant_type=authorization_code" in request.content
        id_token = jwt.encode({"preferred_username": "me@corp.com"}, "k", algorithm="HS256")
        return httpx.Response(
            200,
            json={
                "access_token": "AT",
                "refresh_token": "RT",
                "expires_in": 3600,
                "id_token": id_token,
            },
        )

    with mock_ms(handler):
        tokens = await mscal.exchange_code("the-code")
    assert (tokens.access_token, tokens.refresh_token, tokens.email) == (
        "AT",
        "RT",
        "me@corp.com",
    )


async def test_exchange_code_falls_back_to_profile_for_email(ms_creds):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/token"):
            return httpx.Response(
                200, json={"access_token": "AT", "refresh_token": "RT", "expires_in": 60}
            )
        return httpx.Response(200, json={"mail": None, "userPrincipalName": "upn@corp.com"})

    with mock_ms(handler):
        tokens = await mscal.exchange_code("c")
    assert tokens.email == "upn@corp.com"


async def test_revoked_grant_asks_user_to_reconnect_and_hides_trace_ids(ms_creds):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={
                "error": "invalid_grant",
                "error_description": "AADSTS70008: The refresh token expired.\r\nTrace ID: abc\r\nTimestamp: x",
            },
        )

    with mock_ms(handler):
        with pytest.raises(gcal.GoogleCalendarError) as exc:
            await mscal.refresh_access_token("RT")
    assert exc.value.reauth is True
    assert exc.value.message == "AADSTS70008: The refresh token expired."


# --------------------------------------------------------------------------
# Graph calls
# --------------------------------------------------------------------------


def test_windows_zone_names_become_iana_names():
    assert mscal.to_iana_timezone("India Standard Time") == "Asia/Kolkata"
    assert mscal.to_iana_timezone("Pacific Standard Time") == "America/Los_Angeles"
    assert mscal.to_iana_timezone("Asia/Tokyo") == "Asia/Tokyo"
    assert mscal.to_iana_timezone("Nonsense Time") == "UTC"
    assert mscal.to_iana_timezone(None) == "UTC"


async def test_list_calendars_puts_default_first_and_skips_read_only():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "value": [
                    {"id": "b", "name": "Team", "isDefaultCalendar": False, "canEdit": True},
                    {"id": "ro", "name": "Holidays", "isDefaultCalendar": False, "canEdit": False},
                    {"id": "a", "name": "Calendar", "isDefaultCalendar": True, "canEdit": True},
                ]
            },
        )

    with mock_ms(handler):
        calendars = await mscal.list_calendars("AT")
    assert [c["id"] for c in calendars] == ["a", "b"]
    assert calendars[0]["primary"] is True


async def test_busy_periods_ignore_free_and_cancelled_events():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["prefer"] = request.headers.get("Prefer")
        seen["url"] = str(request.url)
        return httpx.Response(
            200,
            json={
                "value": [
                    {
                        "start": {"dateTime": "2026-11-20T11:00:00.0000000"},
                        "end": {"dateTime": "2026-11-20T11:30:00.0000000"},
                        "showAs": "busy",
                    },
                    {
                        "start": {"dateTime": "2026-11-20T12:00:00.0000000"},
                        "end": {"dateTime": "2026-11-20T13:00:00.0000000"},
                        "showAs": "free",
                    },
                    {
                        "start": {"dateTime": "2026-11-20T14:00:00.0000000"},
                        "end": {"dateTime": "2026-11-20T15:00:00.0000000"},
                        "showAs": "busy",
                        "isCancelled": True,
                    },
                    {
                        "start": {"dateTime": "2026-11-20T16:00:00.0000000"},
                        "end": {"dateTime": "2026-11-20T17:00:00.0000000"},
                        "showAs": "oof",
                    },
                ]
            },
        )

    start = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)
    with mock_ms(handler):
        busy = await mscal.get_busy_periods("AT", "cal-id", start, datetime(2026, 11, 20, 18, 0, tzinfo=UTC))
    assert busy == [
        (datetime(2026, 11, 20, 11, 0, tzinfo=UTC), datetime(2026, 11, 20, 11, 30, tzinfo=UTC)),
        (datetime(2026, 11, 20, 16, 0, tzinfo=UTC), datetime(2026, 11, 20, 17, 0, tzinfo=UTC)),
    ]
    assert seen["prefer"] == 'outlook.timezone="UTC"'
    assert "startDateTime=2026-11-20T10%3A00%3A00Z" in seen["url"]


async def test_create_accepts_201_and_delete_of_missing_event_is_success():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(201, json={"id": "evt-1"})
        return httpx.Response(404, json={"error": {"code": "ErrorItemNotFound", "message": "gone"}})

    with mock_ms(handler):
        assert (await mscal.create_event("AT", "cal", {}))["id"] == "evt-1"
        await mscal.delete_event("AT", "cal", "evt-1")


async def test_unauthorized_call_marks_reauth():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401, json={"error": {"code": "InvalidAuthenticationToken", "message": "Access token has expired."}}
        )

    with mock_ms(handler):
        with pytest.raises(gcal.GoogleCalendarError) as exc:
            await mscal.create_event("AT", "cal", {})
    assert exc.value.reauth is True and exc.value.status == 401


def test_event_body_uses_graph_fields_and_no_attendees():
    start = parse_slot("2026-11-20", "11:00 AM", "Asia/Kolkata")
    body = mscal.build_event_body(apt(), start, "Asia/Kolkata")
    assert body["subject"] == "Site visit"
    assert body["start"] == {"dateTime": "2026-11-20T11:00:00", "timeZone": "Asia/Kolkata"}
    assert body["end"]["dateTime"] == "2026-11-20T11:30:00"
    assert "attendees" not in body
    assert "Phone: +91 99" in body["body"]["content"]


# --------------------------------------------------------------------------
# sync uses the connected provider
# --------------------------------------------------------------------------


def ms_handle(tz="Asia/Kolkata"):
    return sync.CalendarHandle(
        connection_id=2, access_token="AT", calendar_id="cal", time_zone=tz, provider="microsoft"
    )


def fake_db():
    db = MagicMock()
    db.list_user_appointments_on_date = AsyncMock(return_value=[])
    db.set_appointment_google_sync = AsyncMock()
    db.set_calendar_status = AsyncMock()
    return db


async def test_booking_is_mirrored_to_outlook_not_google():
    create = AsyncMock(return_value={"id": "ms-evt"})
    google_create = AsyncMock()
    db = fake_db()
    with (
        patch.object(sync, "db_client", db),
        patch.object(sync, "get_calendar_handle", AsyncMock(return_value=ms_handle())),
        patch.object(mscal, "create_event", create),
        patch.object(gcal, "create_event", google_create),
    ):
        assert await sync.sync_appointment(apt()) == "synced"
    google_create.assert_not_called()
    body = create.call_args.args[2]
    assert body["subject"] == "Site visit"
    db.set_appointment_google_sync.assert_awaited_with(1, event_id="ms-evt", status="synced", provider="microsoft")


async def test_outlook_busy_time_refuses_the_slot_and_outage_does_not():
    busy = [(datetime(2026, 11, 20, 5, 30, tzinfo=UTC), datetime(2026, 11, 20, 6, 0, tzinfo=UTC))]
    with (
        patch.object(sync, "db_client", fake_db()),
        patch.object(sync, "get_calendar_handle", AsyncMock(return_value=ms_handle())),
        patch.object(mscal, "get_busy_periods", AsyncMock(return_value=busy)),
    ):
        # 11:00 IST == 05:30 UTC
        result = await sync.check_slot_free(9, "2026-11-20", "11:00 AM", 30)
    assert result.free is False

    boom = AsyncMock(side_effect=gcal.GoogleCalendarError("down", status=500))
    with (
        patch.object(sync, "db_client", fake_db()),
        patch.object(sync, "get_calendar_handle", AsyncMock(return_value=ms_handle())),
        patch.object(mscal, "get_busy_periods", boom),
    ):
        assert (await sync.check_slot_free(9, "2026-11-20", "11:00 AM", 30)).free


async def test_cancelled_booking_deletes_the_outlook_event():
    delete = AsyncMock()
    with (
        patch.object(sync, "db_client", fake_db()),
        patch.object(sync, "get_calendar_handle", AsyncMock(return_value=ms_handle())),
        patch.object(mscal, "delete_event", delete),
    ):
        await sync.sync_appointment(apt(status="cancelled", microsoft_event_id="ms-evt"))
    delete.assert_awaited_once_with("AT", "cal", "ms-evt")


async def test_handle_comes_from_the_provider_the_user_connected():
    conn = SimpleNamespace(
        id=3,
        status="active",
        refresh_token_enc="x",
        access_token_enc=None,
        token_expires_at=None,
        time_zone="Asia/Kolkata",
        calendar_id="cal",
    )

    async def get_conn(user_id, provider="google"):
        return conn if provider == "microsoft" else None

    db = MagicMock()
    db.get_calendar_connection = get_conn
    db.update_calendar_tokens = AsyncMock()
    db.set_calendar_status = AsyncMock()
    tokens = gcal.TokenSet("NEW", None, datetime(2099, 1, 1, tzinfo=UTC))
    with (
        patch.object(sync, "db_client", db),
        patch.object(sync, "decrypt_token", lambda v: "RT"),
        patch.object(mscal, "MICROSOFT_CLIENT_ID", "id"),
        patch.object(mscal, "MICROSOFT_CLIENT_SECRET", "secret"),
        patch.object(mscal, "refresh_access_token", AsyncMock(return_value=tokens)),
    ):
        handle = await sync.get_calendar_handle(9)
    assert handle is not None and handle.provider == "microsoft" and handle.access_token == "NEW"


# --------------------------------------------------------------------------
# both providers at once
# --------------------------------------------------------------------------


async def test_connecting_microsoft_is_allowed_while_google_is_connected(ms_creds):
    async def get_conn(user_id, provider="google"):
        return object() if provider == "google" else None

    db = MagicMock()
    db.get_calendar_connection = get_conn
    with patch.object(routes, "db_client", db):
        result = await routes.microsoft_connect(SimpleNamespace(id=9))
    assert result.auth_url.startswith("https://login.microsoftonline.com/")

async def test_connecting_microsoft_returns_a_consent_url_when_nothing_else_is_connected(ms_creds):
    db = MagicMock()
    db.get_calendar_connection = AsyncMock(return_value=None)
    with patch.object(routes, "db_client", db):
        result = await routes.microsoft_connect(SimpleNamespace(id=9))
    assert result.auth_url.startswith("https://login.microsoftonline.com/")


async def test_microsoft_connect_says_when_the_server_is_not_set_up():
    with (
        patch.object(mscal, "MICROSOFT_CLIENT_ID", ""),
        patch.object(mscal, "MICROSOFT_CLIENT_SECRET", ""),
    ):
        with pytest.raises(HTTPException) as exc:
            await routes.microsoft_connect(SimpleNamespace(id=9))
    assert exc.value.status_code == 503


async def test_callback_stores_the_connection_with_the_mailbox_time_zone(ms_creds):
    user = SimpleNamespace(id=9, is_active=True, selected_organization_id=5)
    db = MagicMock()
    db.get_user_by_id = AsyncMock(return_value=user)
    db.get_calendar_connection = AsyncMock(return_value=None)
    db.upsert_calendar_connection = AsyncMock()
    tokens = gcal.TokenSet("AT", "RT", datetime(2099, 1, 1, tzinfo=UTC), "me@corp.com")
    state = mscal.create_state_token(9)
    with (
        patch.object(routes, "db_client", db),
        patch.object(mscal, "exchange_code", AsyncMock(return_value=tokens)),
        patch.object(
            mscal,
            "list_calendars",
            AsyncMock(return_value=[{"id": "cal", "name": "Calendar", "primary": True, "time_zone": None}]),
        ),
        patch.object(mscal, "get_mailbox_time_zone", AsyncMock(return_value="Asia/Kolkata")),
    ):
        response = await routes.microsoft_callback(code="c", state=state, error=None)
    assert "calendar=connected" in response.headers["location"]
    assert "provider=microsoft" in response.headers["location"]
    kwargs = db.upsert_calendar_connection.await_args.kwargs
    assert kwargs["provider"] == "microsoft"
    assert kwargs["time_zone"] == "Asia/Kolkata"
    assert kwargs["account_email"] == "me@corp.com"
    # Tokens are stored encrypted, never in plain text.
    assert kwargs["access_token_enc"] != "AT" and kwargs["refresh_token_enc"] != "RT"


async def test_callback_reports_a_denied_consent_in_plain_words():
    response = await routes.microsoft_callback(code=None, state=None, error="access_denied")
    assert "calendar=error" in response.headers["location"]
    assert "Microsoft+access+was+not+granted" in response.headers["location"]

# --------------------------------------------------------------------------
# Google and Microsoft connected together
# --------------------------------------------------------------------------


def g_handle():
    return sync.CalendarHandle(
        connection_id=1, access_token="GAT", calendar_id="primary", time_zone="Asia/Kolkata", provider="google"
    )


def both_handles():
    return AsyncMock(
        side_effect=lambda user_id, provider=None: g_handle() if provider == "google" else ms_handle()
    )


async def test_booking_goes_to_both_calendars_when_both_are_connected():
    g_create = AsyncMock(return_value={"id": "g-evt"})
    m_create = AsyncMock(return_value={"id": "m-evt"})
    db = fake_db()
    with (
        patch.object(sync, "db_client", db),
        patch.object(sync, "get_calendar_handle", both_handles()),
        patch.object(gcal, "create_event", g_create),
        patch.object(mscal, "create_event", m_create),
    ):
        assert await sync.sync_appointment(apt()) == "synced"
    g_create.assert_awaited_once()
    m_create.assert_awaited_once()
    # Each provider keeps its own event id on the booking.
    db.set_appointment_google_sync.assert_any_await(1, event_id="g-evt", status="synced")
    db.set_appointment_google_sync.assert_any_await(
        1, event_id="m-evt", status="synced", provider="microsoft"
    )


async def test_booking_goes_only_to_the_one_calendar_that_is_connected():
    g_create = AsyncMock(return_value={"id": "g-evt"})
    m_create = AsyncMock()
    only_google = AsyncMock(
        side_effect=lambda user_id, provider=None: g_handle() if provider == "google" else None
    )
    with (
        patch.object(sync, "db_client", fake_db()),
        patch.object(sync, "get_calendar_handle", only_google),
        patch.object(gcal, "create_event", g_create),
        patch.object(mscal, "create_event", m_create),
    ):
        assert await sync.sync_appointment(apt()) == "synced"
    g_create.assert_awaited_once()
    m_create.assert_not_called()


async def test_one_calendar_failing_does_not_stop_the_other():
    g_create = AsyncMock(side_effect=gcal.GoogleCalendarError("down", status=500))
    m_create = AsyncMock(return_value={"id": "m-evt"})
    db = fake_db()
    with (
        patch.object(sync, "db_client", db),
        patch.object(sync, "get_calendar_handle", both_handles()),
        patch.object(gcal, "create_event", g_create),
        patch.object(mscal, "create_event", m_create),
    ):
        # The booking is reported as not fully synced, but never raises.
        assert await sync.sync_appointment(apt()) == "failed"
    db.set_appointment_google_sync.assert_any_await(
        1, event_id="m-evt", status="synced", provider="microsoft"
    )
    assert any(
        c.kwargs.get("status") == "failed" and "provider" not in c.kwargs
        for c in db.set_appointment_google_sync.await_args_list
    )


async def test_busy_in_either_calendar_refuses_the_slot():
    busy = [(datetime(2026, 11, 20, 5, 30, tzinfo=UTC), datetime(2026, 11, 20, 6, 0, tzinfo=UTC))]
    # Google is free, Outlook is busy at 11:00 IST.
    with (
        patch.object(sync, "db_client", fake_db()),
        patch.object(sync, "get_calendar_handle", both_handles()),
        patch.object(gcal, "get_busy_periods", AsyncMock(return_value=[])),
        patch.object(mscal, "get_busy_periods", AsyncMock(return_value=busy)),
    ):
        result = await sync.check_slot_free(9, "2026-11-20", "11:00 AM", 30)
    assert (result.free, result.reason) == (False, "microsoft")

    with (
        patch.object(sync, "db_client", fake_db()),
        patch.object(sync, "get_calendar_handle", both_handles()),
        patch.object(gcal, "get_busy_periods", AsyncMock(return_value=[])),
        patch.object(mscal, "get_busy_periods", AsyncMock(return_value=[])),
    ):
        assert (await sync.check_slot_free(9, "2026-11-20", "11:00 AM", 30)).free


async def test_cancelling_removes_the_event_from_each_calendar_using_its_own_id():
    g_delete, m_delete = AsyncMock(), AsyncMock()
    with (
        patch.object(sync, "db_client", fake_db()),
        patch.object(sync, "get_calendar_handle", both_handles()),
        patch.object(gcal, "delete_event", g_delete),
        patch.object(mscal, "delete_event", m_delete),
    ):
        await sync.sync_appointment(
            apt(status="cancelled", google_event_id="g-evt", microsoft_event_id="m-evt")
        )
        g_delete.assert_awaited_once_with("GAT", "primary", "g-evt")
        m_delete.assert_awaited_once_with("AT", "cal", "m-evt")

        g_delete.reset_mock()
        m_delete.reset_mock()
        await sync.remove_appointment_from_google(
            apt(google_event_id="g-evt", microsoft_event_id="m-evt")
        )
    g_delete.assert_awaited_once_with("GAT", "primary", "g-evt")
    m_delete.assert_awaited_once_with("AT", "cal", "m-evt")
