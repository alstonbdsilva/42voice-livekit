"""Google Calendar connection: scheduling, crypto, Google client and sync rules.

Nothing here touches the network or a database: Google is replaced by an
httpx MockTransport and the DB client by AsyncMocks.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import jwt
import pytest

from api.routes.calendar import _can_access
from api.services.calendar import google_calendar as gcal
from api.services.calendar import sync
from api.services.calendar.scheduling import (
    build_event_body,
    find_conflict,
    parse_slot,
)
from api.services.dashboard.scope import DashboardScope
from api.utils.token_crypto import decrypt_token, encrypt_token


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


# --------------------------------------------------------------------------
# scheduling
# --------------------------------------------------------------------------


def test_parse_slot_reads_common_time_formats():
    assert parse_slot("2026-11-20", "11:00 AM", "UTC").hour == 11
    assert parse_slot("2026-11-20", "3 pm", "UTC").hour == 15
    assert parse_slot("2026-11-20", "15:30", "UTC").minute == 30


@pytest.mark.parametrize(
    "date,time", [("20/11/2026", "11:00 AM"), ("2026-11-20", "soon"), (None, None)]
)
def test_parse_slot_returns_none_when_unreadable(date, time):
    assert parse_slot(date, time, "UTC") is None


def test_find_conflict_detects_overlap_but_not_adjacent_slots():
    existing = [apt(id=1, time="11:00 AM", duration=30)]
    assert find_conflict(existing, "2026-11-20", "11:15 AM", 30) is existing[0]
    assert find_conflict(existing, "2026-11-20", "11:00 AM", 30) is existing[0]
    # 11:30 starts exactly when the other ends: allowed.
    assert find_conflict(existing, "2026-11-20", "11:30 AM", 30) is None
    assert find_conflict(existing, "2026-11-20", "10:30 AM", 30) is None


def test_find_conflict_ignores_cancelled_and_self_and_other_days():
    existing = [
        apt(id=1, status="cancelled"),
        apt(id=2, date="2026-11-21"),
        apt(id=3, time="garbage"),
    ]
    assert find_conflict(existing, "2026-11-20", "11:00 AM", 30) is None
    own = [apt(id=7)]
    assert find_conflict(own, "2026-11-20", "11:00 AM", 30, ignore_id=7) is None


def test_event_body_has_time_zone_and_no_attendees():
    start = parse_slot("2026-11-20", "11:00 AM", "Asia/Kolkata")
    body = build_event_body(apt(), start, "Asia/Kolkata")
    assert body["start"] == {"dateTime": "2026-11-20T11:00:00", "timeZone": "Asia/Kolkata"}
    assert body["end"]["dateTime"] == "2026-11-20T11:30:00"
    assert "attendees" not in body  # no invitations are emailed
    assert "Phone: +91 99" in body["description"]
    assert body["extendedProperties"]["private"]["voice42_appointment_uuid"] == "uuid-1"


# --------------------------------------------------------------------------
# token encryption
# --------------------------------------------------------------------------


def test_token_encryption_round_trip_and_is_not_plain_text():
    secret = "ya29.a0-secret-token"
    stored = encrypt_token(secret)
    assert secret not in stored
    assert decrypt_token(stored) == secret


def test_decrypt_returns_none_for_garbage():
    assert decrypt_token("not-a-valid-token") is None


# --------------------------------------------------------------------------
# google client
# --------------------------------------------------------------------------


@pytest.fixture
def google_creds():
    with (
        patch.object(gcal, "GOOGLE_CLIENT_ID", "client-id"),
        patch.object(gcal, "GOOGLE_CLIENT_SECRET", "client-secret"),
        patch.object(gcal, "GOOGLE_OAUTH_REDIRECT_URI", "https://app.test/cb"),
    ):
        yield


def mock_google(handler):
    """Make the Google client talk to ``handler`` instead of the network."""
    transport = httpx.MockTransport(handler)
    return patch.object(
        gcal, "_new_client", lambda: httpx.AsyncClient(transport=transport)
    )


def test_authorization_url_asks_for_offline_access_and_least_scopes(google_creds):
    url = gcal.build_authorization_url("STATE123")
    assert url.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    assert "client_id=client-id" in url
    assert "access_type=offline" in url
    assert "prompt=consent" in url
    assert "state=STATE123" in url
    assert "calendar.events" in url
    # Never asks for full read/write access to the whole calendar account.
    assert "https://www.googleapis.com/auth/calendar" not in gcal.SCOPES
    assert "https://www.googleapis.com/auth/calendar.readonly" not in gcal.SCOPES


def test_state_token_round_trip_and_rejects_other_tokens():
    assert gcal.verify_state_token(gcal.create_state_token(42)) == 42
    with pytest.raises(gcal.GoogleCalendarError):
        gcal.verify_state_token("garbage")
    # A normal login token must not work as a connect state.
    from api.utils.auth import create_jwt_token

    with pytest.raises(gcal.GoogleCalendarError):
        gcal.verify_state_token(create_jwt_token(42, "a@b.com"))


async def test_exchange_code_returns_tokens_and_email(google_creds):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = request.content.decode()
        id_token = jwt.encode({"email": "owner@gmail.com"}, "k", algorithm="HS256")
        return httpx.Response(
            200,
            json={
                "access_token": "AT",
                "refresh_token": "RT",
                "expires_in": 3600,
                "id_token": id_token,
            },
        )

    with mock_google(handler):
        tokens = await gcal.exchange_code("the-code")
    assert (tokens.access_token, tokens.refresh_token, tokens.email) == ("AT", "RT", "owner@gmail.com")
    assert "grant_type=authorization_code" in seen["body"]
    assert "client_secret=client-secret" in seen["body"]
    assert tokens.expires_at > datetime.now(UTC) + timedelta(minutes=50)


async def test_refresh_with_revoked_grant_asks_user_to_reconnect(google_creds):
    def handler(request):
        return httpx.Response(
            400, json={"error": "invalid_grant", "error_description": "Token revoked"}
        )

    with mock_google(handler):
        with pytest.raises(gcal.GoogleCalendarError) as exc:
            await gcal.refresh_access_token("RT")
    assert exc.value.reauth is True


async def test_list_calendars_puts_primary_first(google_creds):
    def handler(request):
        assert request.headers["Authorization"] == "Bearer AT"
        return httpx.Response(
            200,
            json={
                "items": [
                    {"id": "work@x.com", "summary": "Work", "timeZone": "UTC"},
                    {"id": "me@x.com", "summary": "Me", "primary": True, "timeZone": "Asia/Kolkata"},
                ]
            },
        )

    with mock_google(handler):
        calendars = await gcal.list_calendars("AT")
    assert [c["id"] for c in calendars] == ["me@x.com", "work@x.com"]
    assert calendars[0]["time_zone"] == "Asia/Kolkata"


async def test_busy_periods_are_parsed_as_aware_datetimes(google_creds):
    def handler(request):
        return httpx.Response(
            200,
            json={
                "calendars": {
                    "primary": {
                        "busy": [
                            {"start": "2026-11-20T05:30:00Z", "end": "2026-11-20T06:00:00Z"}
                        ]
                    }
                }
            },
        )

    start = datetime(2026, 11, 20, 5, 30, tzinfo=UTC)
    with mock_google(handler):
        busy = await gcal.get_busy_periods("AT", "primary", start, start + timedelta(minutes=30))
    assert busy == [(start, start + timedelta(minutes=30))]


async def test_delete_event_treats_already_gone_as_success(google_creds):
    with mock_google(lambda r: httpx.Response(404, json={"error": {"message": "Not Found"}})):
        await gcal.delete_event("AT", "primary", "evt")  # must not raise


async def test_unauthorized_call_marks_reauth(google_creds):
    with mock_google(lambda r: httpx.Response(401, json={"error": {"message": "Invalid Credentials"}})):
        with pytest.raises(gcal.GoogleCalendarError) as exc:
            await gcal.create_event("AT", "primary", {})
    assert exc.value.reauth is True and exc.value.status == 401


# --------------------------------------------------------------------------
# sync rules
# --------------------------------------------------------------------------


def handle(tz="UTC"):
    return sync.CalendarHandle(
        connection_id=1, access_token="AT", calendar_id="primary", time_zone=tz
    )


def fake_db(**overrides):
    db = MagicMock()
    for name in (
        "list_user_appointments_on_date",
        "set_appointment_google_sync",
        "set_calendar_status",
    ):
        setattr(db, name, AsyncMock(return_value=[] if "list" in name else None))
    for k, v in overrides.items():
        setattr(db, k, v)
    return db


async def test_slot_is_refused_when_database_already_has_that_time():
    db = fake_db(list_user_appointments_on_date=AsyncMock(return_value=[apt()]))
    with patch.object(sync, "db_client", db), patch.object(
        sync, "get_calendar_handle", AsyncMock(return_value=None)
    ):
        result = await sync.check_slot_free(9, "2026-11-20", "11:00 AM", 30)
    assert (result.free, result.reason) == (False, "database")


async def test_slot_is_refused_when_google_calendar_is_busy():
    busy = [(datetime(2026, 11, 20, 11, 0, tzinfo=UTC), datetime(2026, 11, 20, 11, 30, tzinfo=UTC))]
    with (
        patch.object(sync, "db_client", fake_db()),
        patch.object(sync, "get_calendar_handle", AsyncMock(return_value=handle())),
        patch.object(sync.gcal, "get_busy_periods", AsyncMock(return_value=busy)),
    ):
        result = await sync.check_slot_free(9, "2026-11-20", "11:00 AM", 30)
    assert (result.free, result.reason) == (False, "google")


async def test_slot_is_free_when_google_is_empty_or_unreachable():
    with (
        patch.object(sync, "db_client", fake_db()),
        patch.object(sync, "get_calendar_handle", AsyncMock(return_value=handle())),
        patch.object(sync.gcal, "get_busy_periods", AsyncMock(return_value=[])),
    ):
        assert (await sync.check_slot_free(9, "2026-11-20", "11:00 AM", 30)).free

    boom = AsyncMock(side_effect=gcal.GoogleCalendarError("down", status=500))
    with (
        patch.object(sync, "db_client", fake_db()),
        patch.object(sync, "get_calendar_handle", AsyncMock(return_value=handle())),
        patch.object(sync.gcal, "get_busy_periods", boom),
    ):
        # A Google outage must not turn into a refused booking.
        assert (await sync.check_slot_free(9, "2026-11-20", "11:00 AM", 30)).free


async def test_sync_does_nothing_for_users_without_a_calendar():
    db = fake_db()
    with patch.object(sync, "db_client", db), patch.object(
        sync, "get_calendar_handle", AsyncMock(return_value=None)
    ):
        assert await sync.sync_appointment(apt()) == "skipped"
    db.set_appointment_google_sync.assert_not_called()


async def test_sync_creates_event_and_stores_its_id():
    db = fake_db()
    create = AsyncMock(return_value={"id": "evt-1"})
    with (
        patch.object(sync, "db_client", db),
        patch.object(sync, "get_calendar_handle", AsyncMock(return_value=handle("Asia/Kolkata"))),
        patch.object(sync.gcal, "create_event", create),
    ):
        assert await sync.sync_appointment(apt()) == "synced"
    body = create.call_args.args[2]
    assert body["start"]["timeZone"] == "Asia/Kolkata"
    db.set_appointment_google_sync.assert_awaited_with(1, event_id="evt-1", status="synced")


async def test_sync_updates_existing_event_and_recreates_if_deleted_in_google():
    db = fake_db()
    update = AsyncMock(return_value={})
    with (
        patch.object(sync, "db_client", db),
        patch.object(sync, "get_calendar_handle", AsyncMock(return_value=handle())),
        patch.object(sync.gcal, "update_event", update),
    ):
        assert await sync.sync_appointment(apt(google_event_id="evt-1")) == "synced"
    update.assert_awaited_once()

    gone = AsyncMock(side_effect=gcal.GoogleCalendarError("Not Found", status=404))
    create = AsyncMock(return_value={"id": "evt-2"})
    with (
        patch.object(sync, "db_client", db),
        patch.object(sync, "get_calendar_handle", AsyncMock(return_value=handle())),
        patch.object(sync.gcal, "update_event", gone),
        patch.object(sync.gcal, "create_event", create),
    ):
        assert await sync.sync_appointment(apt(google_event_id="evt-1")) == "synced"
    db.set_appointment_google_sync.assert_awaited_with(1, event_id="evt-2", status="synced")


async def test_cancelled_booking_removes_the_google_event():
    db = fake_db()
    delete = AsyncMock()
    with (
        patch.object(sync, "db_client", db),
        patch.object(sync, "get_calendar_handle", AsyncMock(return_value=handle())),
        patch.object(sync.gcal, "delete_event", delete),
    ):
        result = await sync.sync_appointment(apt(status="cancelled", google_event_id="evt-1"))
    assert result == "synced"
    delete.assert_awaited_once_with("AT", "primary", "evt-1")
    db.set_appointment_google_sync.assert_awaited_with(1, event_id=None, status="synced")


async def test_google_failure_is_recorded_and_never_raised():
    db = fake_db()
    boom = AsyncMock(side_effect=gcal.GoogleCalendarError("Invalid Credentials", status=401, reauth=True))
    with (
        patch.object(sync, "db_client", db),
        patch.object(sync, "get_calendar_handle", AsyncMock(return_value=handle())),
        patch.object(sync.gcal, "create_event", boom),
    ):
        assert await sync.sync_appointment(apt()) == "failed"
    # Token no longer works: the user is asked to reconnect.
    db.set_calendar_status.assert_awaited_with(1, "needs_reconnect", "Invalid Credentials")
    assert db.set_appointment_google_sync.await_args.kwargs["status"] == "failed"


# --------------------------------------------------------------------------
# who can touch which appointment
# --------------------------------------------------------------------------


def test_appointment_access_follows_the_three_roles():
    mine = apt(organization_id=5, user_id=9)
    legacy = apt(organization_id=None, user_id=None)
    superadmin = DashboardScope("superadmin", None, None)
    partner = DashboardScope("partner", 5, None)
    client = DashboardScope("client", 5, 9)

    assert _can_access(mine, superadmin) and _can_access(legacy, superadmin)
    assert _can_access(mine, partner) and not _can_access(legacy, partner)
    assert _can_access(mine, client) and not _can_access(legacy, client)
    # Another partner's / client's booking is not reachable.
    other = apt(organization_id=6, user_id=10)
    assert not _can_access(other, partner)
    assert not _can_access(other, client)
