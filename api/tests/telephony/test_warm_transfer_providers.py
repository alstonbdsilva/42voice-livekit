"""Provider webhook and ARI handler tests for warm transfer confirmation."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import urlencode

import pytest
from starlette.requests import Request
from twilio.request_validator import RequestValidator

from api.services.telephony.providers.twilio.provider import TwilioProvider
from api.services.telephony.providers.twilio.routes import (
    handle_twilio_warm_transfer_answer,
    handle_twilio_warm_transfer_confirm,
    handle_twilio_warm_transfer_timeout,
)
from api.services.telephony.transfer_event_protocol import TransferContext


def _twilio_provider() -> TwilioProvider:
    return TwilioProvider(
        {
            "account_sid": "AC123",
            "auth_token": "twilio-auth-token",
            "from_numbers": ["+15551230002"],
        }
    )


def _request(path: str, form_data: dict[str, str], headers: dict[str, str] | None = None) -> Request:
    body = urlencode(form_data).encode("utf-8")
    request_headers = [
        (b"content-type", b"application/x-www-form-urlencoded"),
        *[
            (name.lower().encode("ascii"), value.encode("ascii"))
            for name, value in (headers or {}).items()
        ],
    ]

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(
        {
            "type": "http",
            "method": "POST",
            "scheme": "https",
            "server": ("example.test", 443),
            "path": path,
            "query_string": b"",
            "headers": request_headers,
        },
        receive,
    )


def _sign(provider: TwilioProvider, path: str, form_data: dict[str, str]) -> str:
    validator = RequestValidator(provider.auth_token)
    return validator.compute_signature(f"https://example.test{path}", form_data)


def _warm_context(**overrides) -> TransferContext:
    values = dict(
        transfer_id="transfer-1",
        call_sid="CADEST",
        target_number="+15551230003",
        tool_uuid="tool-1",
        original_call_sid="CAORIG",
        conference_name="conference-1",
        initiated_at=0,
        workflow_run_id=123,
        transfer_mode="warm",
        whisper_message="Incoming transfer. Press 1 to accept the call, or press 2 to decline.",
        accept_digit="1",
        decline_digit="2",
        confirmation_timeout=15,
    )
    values.update(overrides)
    return TransferContext(**values)


@pytest.mark.asyncio
async def test_twilio_warm_answer_returns_gather_and_does_not_bridge():
    provider = _twilio_provider()
    path = "/api/v1/telephony/twilio/warm-transfer/transfer-1"
    form = {"CallSid": "CADEST"}
    request = _request(path, form, {"x-twilio-signature": _sign(provider, path, form)})
    context = _warm_context()
    manager = SimpleNamespace(
        get_transfer_context=AsyncMock(return_value=context),
        store_transfer_context=AsyncMock(),
    )

    with (
        patch(
            "api.services.telephony.providers.twilio.routes.get_call_transfer_manager",
            new=AsyncMock(return_value=manager),
        ),
        patch(
            "api.services.telephony.providers.twilio.routes._twilio_transfer_provider",
            new=AsyncMock(return_value=provider),
        ),
        patch(
            "api.services.telephony.providers.twilio.routes.get_backend_endpoints",
            new=AsyncMock(return_value=("https://example.test", "wss://example.test")),
        ),
    ):
        response = await handle_twilio_warm_transfer_answer("transfer-1", request)

    body = response.body.decode()
    assert "<Gather" in body
    assert "Press 1 to accept" in body
    assert "<Conference" not in body


@pytest.mark.asyncio
async def test_twilio_warm_accept_joins_conference_and_publishes_success():
    provider = _twilio_provider()
    path = "/api/v1/telephony/twilio/warm-transfer/transfer-1/confirm"
    form = {"CallSid": "CADEST", "Digits": "1"}
    request = _request(path, form, {"x-twilio-signature": _sign(provider, path, form)})
    context = _warm_context()
    manager = SimpleNamespace(
        get_transfer_context=AsyncMock(return_value=context),
        store_transfer_context=AsyncMock(),
        claim_transfer_step=AsyncMock(return_value=True),
        publish_transfer_event=AsyncMock(),
    )

    with (
        patch(
            "api.services.telephony.providers.twilio.routes.get_call_transfer_manager",
            new=AsyncMock(return_value=manager),
        ),
        patch(
            "api.services.telephony.providers.twilio.routes._twilio_transfer_provider",
            new=AsyncMock(return_value=provider),
        ),
    ):
        response = await handle_twilio_warm_transfer_confirm("transfer-1", request)

    assert b"<Conference" in response.body
    event = manager.publish_transfer_event.await_args.args[0]
    assert event.action == "destination_answered"


@pytest.mark.asyncio
async def test_twilio_warm_decline_hangs_up_and_publishes_declined():
    provider = _twilio_provider()
    path = "/api/v1/telephony/twilio/warm-transfer/transfer-1/confirm"
    form = {"CallSid": "CADEST", "Digits": "2"}
    request = _request(path, form, {"x-twilio-signature": _sign(provider, path, form)})
    context = _warm_context()
    manager = SimpleNamespace(
        get_transfer_context=AsyncMock(return_value=context),
        store_transfer_context=AsyncMock(),
        claim_transfer_step=AsyncMock(return_value=True),
        publish_transfer_event=AsyncMock(),
    )

    with (
        patch(
            "api.services.telephony.providers.twilio.routes.get_call_transfer_manager",
            new=AsyncMock(return_value=manager),
        ),
        patch(
            "api.services.telephony.providers.twilio.routes._twilio_transfer_provider",
            new=AsyncMock(return_value=provider),
        ),
    ):
        response = await handle_twilio_warm_transfer_confirm("transfer-1", request)

    assert b"<Hangup" in response.body
    event = manager.publish_transfer_event.await_args.args[0]
    assert event.reason == "declined"


@pytest.mark.asyncio
async def test_twilio_warm_timeout_rejects_voicemail():
    provider = _twilio_provider()
    path = "/api/v1/telephony/twilio/warm-transfer/transfer-1/timeout"
    form = {"CallSid": "CADEST"}
    request = _request(path, form, {"x-twilio-signature": _sign(provider, path, form)})
    context = _warm_context()
    manager = SimpleNamespace(
        get_transfer_context=AsyncMock(return_value=context),
        store_transfer_context=AsyncMock(),
        claim_transfer_step=AsyncMock(return_value=True),
        publish_transfer_event=AsyncMock(),
    )

    with (
        patch(
            "api.services.telephony.providers.twilio.routes.get_call_transfer_manager",
            new=AsyncMock(return_value=manager),
        ),
        patch(
            "api.services.telephony.providers.twilio.routes._twilio_transfer_provider",
            new=AsyncMock(return_value=provider),
        ),
    ):
        response = await handle_twilio_warm_transfer_timeout("transfer-1", request)

    assert b"<Hangup" in response.body
    event = manager.publish_transfer_event.await_args.args[0]
    assert event.reason == "unconfirmed_timeout"


@pytest.mark.asyncio
async def test_twilio_transfer_call_uses_webhook_url_for_warm_mode():
    provider = _twilio_provider()
    captured = {}

    class _Resp:
        status = 201

        async def text(self):
            return '{"sid":"CADEST","status":"queued"}'

        async def json(self):
            return {"sid": "CADEST", "status": "queued"}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class _Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def post(self, endpoint, data=None, auth=None):
            captured["data"] = data
            return _Resp()

    with (
        patch(
            "api.services.telephony.providers.twilio.provider.get_backend_endpoints",
            new=AsyncMock(return_value=("https://backend.test", "wss://backend.test")),
        ),
        patch(
            "api.services.telephony.providers.twilio.provider.aiohttp.ClientSession",
            return_value=_Session(),
        ),
    ):
        result = await provider.transfer_call(
            destination="+15551230003",
            transfer_id="transfer-1",
            conference_name="conference-1",
            timeout=30,
            transfer_mode="warm",
            whisper_message="Hello",
        )

    assert result["call_sid"] == "CADEST"
    assert captured["data"]["Url"].endswith("/twilio/warm-transfer/transfer-1")
    assert "Twiml" not in captured["data"]


@pytest.mark.asyncio
async def test_vobiz_warm_xml_gathers_digits_and_confirm_accepts():
    from api.services.telephony.providers.vobiz.routes import (
        handle_vobiz_transfer_xml,
        handle_vobiz_warm_transfer_confirm,
    )

    context = _warm_context()
    manager = SimpleNamespace(
        get_transfer_context=AsyncMock(return_value=context),
        store_transfer_context=AsyncMock(),
        claim_transfer_step=AsyncMock(return_value=True),
        publish_transfer_event=AsyncMock(),
    )
    provider = SimpleNamespace()

    async def _request(path: str, form: dict[str, str]):
        body = urlencode(form).encode()

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        return Request(
            {
                "type": "http",
                "method": "POST",
                "scheme": "https",
                "server": ("example.test", 443),
                "path": path,
                "query_string": b"",
                "headers": [(b"content-type", b"application/x-www-form-urlencoded")],
            },
            receive,
        )

    with (
        patch(
            "api.services.telephony.providers.vobiz.routes.get_call_transfer_manager",
            new=AsyncMock(return_value=manager),
        ),
        patch(
            "api.services.telephony.providers.vobiz.routes._vobiz_transfer_provider",
            new=AsyncMock(return_value=(provider, SimpleNamespace())),
        ),
        patch(
            "api.services.telephony.providers.vobiz.routes._verify_vobiz_callback",
            new=AsyncMock(),
        ),
        patch(
            "api.services.telephony.providers.vobiz.routes.get_backend_endpoints",
            new=AsyncMock(return_value=("https://example.test", "wss://example.test")),
        ),
        patch(
            "api.services.telephony.providers.vobiz.routes.parse_webhook_request",
            new=AsyncMock(side_effect=[
                ({"CallUUID": "dest-uuid"}, ""),
                ({"CallUUID": "dest-uuid", "Digits": "1"}, ""),
            ]),
        ),
    ):
        xml_response = await handle_vobiz_transfer_xml(
            "conference-1",
            "transfer-1",
            await _request(
                "/api/v1/telephony/vobiz/transfer-xml/conference-1/transfer-1",
                {"CallUUID": "dest-uuid"},
            ),
        )
        confirm_response = await handle_vobiz_warm_transfer_confirm(
            "transfer-1",
            await _request(
                "/api/v1/telephony/vobiz/warm-transfer/transfer-1/confirm",
                {"CallUUID": "dest-uuid", "Digits": "1"},
            ),
        )

    assert b"<GetDigits" in xml_response.body
    assert b"<Conference" not in xml_response.body
    assert b"<Conference" in confirm_response.body
    event = manager.publish_transfer_event.await_args.args[0]
    assert event.action == "destination_answered"


@pytest.mark.asyncio
async def test_vobiz_provider_supports_cold_and_warm_transfer():
    from api.services.telephony.providers.vobiz.provider import VobizProvider

    provider = VobizProvider(
        {
            "auth_id": "MA123",
            "auth_token": "token",
            "application_id": "app",
            "from_numbers": ["15551230002"],
        }
    )
    assert provider.supports_transfers() is True
    assert provider.supports_warm_transfer() is True


@pytest.mark.asyncio
async def test_plivo_warm_xml_returns_getdigits_instead_of_conference():
    from api.services.telephony.providers.plivo.provider import PlivoProvider
    from api.services.telephony.providers.plivo.routes import handle_plivo_transfer_xml

    provider = PlivoProvider(
        {
            "auth_id": "MA123",
            "auth_token": "plivo-auth-token",
            "from_numbers": ["+15551230002"],
        }
    )
    provider.verify_inbound_signature = AsyncMock(return_value=True)
    body = urlencode({"CallUUID": "destination-call-uuid"}).encode()

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    request = Request(
        {
            "type": "http",
            "method": "POST",
            "scheme": "https",
            "server": ("example.test", 443),
            "path": "/api/v1/telephony/plivo/transfer-xml/conference-1/transfer-1",
            "query_string": b"",
            "headers": [(b"content-type", b"application/x-www-form-urlencoded")],
        },
        receive,
    )
    context = _warm_context()
    manager = SimpleNamespace(
        get_transfer_context=AsyncMock(return_value=context),
        store_transfer_context=AsyncMock(),
        publish_transfer_event=AsyncMock(),
        claim_transfer_step=AsyncMock(return_value=True),
    )

    with (
        patch(
            "api.services.telephony.providers.plivo.routes.get_call_transfer_manager",
            new=AsyncMock(return_value=manager),
        ),
        patch("api.services.telephony.providers.plivo.routes.db_client") as db_client,
        patch(
            "api.services.telephony.providers.plivo.routes.get_telephony_provider_for_run",
            new=AsyncMock(return_value=provider),
        ),
        patch(
            "api.services.telephony.providers.plivo.routes.get_backend_endpoints",
            new=AsyncMock(return_value=("https://example.test", "wss://example.test")),
        ),
    ):
        db_client.get_workflow_run_by_id = AsyncMock(
            return_value=SimpleNamespace(workflow_id=7)
        )
        db_client.get_workflow_by_id = AsyncMock(
            return_value=SimpleNamespace(organization_id=11)
        )
        response = await handle_plivo_transfer_xml(
            "conference-1", "transfer-1", request
        )

    assert b"<GetDigits" in response.body
    assert b"<Conference" not in response.body
    manager.publish_transfer_event.assert_not_called()


@pytest.mark.asyncio
async def test_ari_warm_answer_waits_for_dtmf_instead_of_bridging():
    from api.services.telephony.ari_manager import ARIConnection

    connection = ARIConnection(
        organization_id=1,
        telephony_configuration_id=10,
        ari_endpoint="http://asterisk.test:8088",
        app_name="voice42",
        app_password="secret",
    )
    context = _warm_context()
    manager = SimpleNamespace(
        store_transfer_channel_mapping=AsyncMock(),
        get_transfer_context=AsyncMock(return_value=context),
        store_transfer_context=AsyncMock(),
        publish_transfer_event=AsyncMock(),
        claim_transfer_step=AsyncMock(return_value=True),
    )
    connection._get_transfer_manager = AsyncMock(return_value=manager)
    connection._play_channel_media = AsyncMock(return_value=True)
    connection._get_redis = AsyncMock(
        return_value=SimpleNamespace(setex=AsyncMock())
    )

    with patch(
        "api.utils.common.get_backend_endpoints",
        new=AsyncMock(return_value=("https://example.test", "wss://example.test")),
    ):
        await connection._handle_destination_answered("transfer-1", "dest-chan")

    manager.publish_transfer_event.assert_not_called()
    assert "dest-chan" in connection._warm_confirmations
    connection._play_channel_media.assert_awaited()
    played_media = connection._play_channel_media.await_args.args[1]
    assert "token=" in played_media

    await connection._handle_warm_transfer_digit("dest-chan", "1")
    event = manager.publish_transfer_event.await_args.args[0]
    assert event.action == "destination_answered"


@pytest.mark.asyncio
async def test_ari_warm_decline_hangs_up_destination():
    from api.services.telephony.ari_manager import ARIConnection

    connection = ARIConnection(
        organization_id=1,
        telephony_configuration_id=10,
        ari_endpoint="http://asterisk.test:8088",
        app_name="voice42",
        app_password="secret",
    )
    context = _warm_context()
    manager = SimpleNamespace(
        get_transfer_context=AsyncMock(return_value=context),
        store_transfer_context=AsyncMock(),
        publish_transfer_event=AsyncMock(),
        claim_transfer_step=AsyncMock(return_value=True),
    )
    connection._get_transfer_manager = AsyncMock(return_value=manager)
    connection._delete_channel = AsyncMock()
    connection._delete_transfer_channel_mapping = AsyncMock()
    connection._warm_confirmations["dest-chan"] = {
        "transfer_id": "transfer-1",
        "timeout_task": None,
    }

    await connection._handle_warm_transfer_digit("dest-chan", "2")
    event = manager.publish_transfer_event.await_args.args[0]
    assert event.reason == "declined"
    connection._delete_channel.assert_awaited_once_with("dest-chan")


@pytest.mark.asyncio
async def test_twilio_transfer_result_rejects_missing_signature():
    from fastapi import HTTPException

    from api.routes.telephony import complete_transfer_function_call

    context = _warm_context()
    manager = SimpleNamespace(get_transfer_context=AsyncMock(return_value=context))
    provider = _twilio_provider()
    request = _request(
        "/api/v1/telephony/transfer-result/transfer-1",
        {"CallSid": "CADEST", "CallStatus": "completed"},
    )

    with (
        patch(
            "api.routes.telephony.get_call_transfer_manager",
            new=AsyncMock(return_value=manager),
        ),
        patch("api.routes.telephony.db_client.get_workflow_run_by_id", new=AsyncMock(return_value=SimpleNamespace(workflow_id=7))),
        patch("api.routes.telephony.db_client.get_workflow_by_id", new=AsyncMock(return_value=SimpleNamespace(organization_id=11))),
        patch(
            "api.services.telephony.factory.get_telephony_provider_for_run",
            new=AsyncMock(return_value=provider),
        ),
    ):
        with pytest.raises(HTTPException) as exc:
            await complete_transfer_function_call("transfer-1", request)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_telnyx_transfer_result_rejects_missing_signature():
    from fastapi import HTTPException

    from api.services.telephony.providers.telnyx.routes import (
        handle_telnyx_transfer_result,
    )

    context = _warm_context()
    manager = SimpleNamespace(get_transfer_context=AsyncMock(return_value=context))
    provider = SimpleNamespace(verify_inbound_signature=AsyncMock(return_value=False))
    body = b'{"data":{"event_type":"call.gather.ended","payload":{"call_control_id":"CADEST","digits":"1"}}}'

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    request = Request(
        {
            "type": "http",
            "method": "POST",
            "scheme": "https",
            "server": ("example.test", 443),
            "path": "/api/v1/telephony/telnyx/transfer-result/transfer-1",
            "query_string": b"",
            "headers": [(b"content-type", b"application/json")],
        },
        receive,
    )

    with (
        patch(
            "api.services.telephony.providers.telnyx.routes.get_call_transfer_manager",
            new=AsyncMock(return_value=manager),
        ),
        patch(
            "api.services.telephony.providers.telnyx.routes._resolve_telnyx_provider",
            new=AsyncMock(return_value=provider),
        ),
    ):
        with pytest.raises(HTTPException) as exc:
            await handle_telnyx_transfer_result("transfer-1", request)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_cloudonix_warm_confirm_rejects_unsigned_request():
    from fastapi import HTTPException

    from api.services.telephony.providers.cloudonix.routes import (
        handle_cloudonix_warm_transfer_confirm,
    )

    context = _warm_context()
    manager = SimpleNamespace(get_transfer_context=AsyncMock(return_value=context))
    body = urlencode({"CallSid": "CADEST", "Digits": "1"}).encode()

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    request = Request(
        {
            "type": "http",
            "method": "POST",
            "scheme": "https",
            "server": ("example.test", 443),
            "path": "/api/v1/telephony/cloudonix/warm-transfer/transfer-1/confirm",
            "query_string": b"",
            "headers": [(b"content-type", b"application/x-www-form-urlencoded")],
        },
        receive,
    )

    with (
        patch(
            "api.services.telephony.providers.cloudonix.routes.get_call_transfer_manager",
            new=AsyncMock(return_value=manager),
        ),
        patch("api.services.telephony.providers.cloudonix.routes.db_client") as db_client,
    ):
        db_client.get_workflow_run_by_id = AsyncMock(return_value=None)
        with pytest.raises(HTTPException) as exc:
            await handle_cloudonix_warm_transfer_confirm("transfer-1", request)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_ari_whisper_endpoint_requires_valid_token():
    from fastapi import HTTPException

    from api.routes.telephony import serve_ari_warm_whisper
    from api.services.telephony.warm_transfer import mint_transfer_token

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    unsigned = Request(
        {
            "type": "http",
            "method": "GET",
            "scheme": "https",
            "server": ("example.test", 443),
            "path": "/api/v1/telephony/ari/warm-whisper/transfer-1.wav",
            "query_string": b"",
            "headers": [],
        },
        receive,
    )
    with pytest.raises(HTTPException) as exc:
        await serve_ari_warm_whisper("transfer-1", unsigned)
    assert exc.value.status_code == 401

    bad = Request(
        {
            "type": "http",
            "method": "GET",
            "scheme": "https",
            "server": ("example.test", 443),
            "path": "/api/v1/telephony/ari/warm-whisper/transfer-1.wav",
            "query_string": b"token=1.deadbeef",
            "headers": [],
        },
        receive,
    )
    with pytest.raises(HTTPException) as exc:
        await serve_ari_warm_whisper("transfer-1", bad)
    assert exc.value.status_code == 401

    token = mint_transfer_token("transfer-1", "whisper")
    signed = Request(
        {
            "type": "http",
            "method": "GET",
            "scheme": "https",
            "server": ("example.test", 443),
            "path": "/api/v1/telephony/ari/warm-whisper/transfer-1.wav",
            "query_string": f"token={token}".encode(),
            "headers": [],
        },
        receive,
    )
    manager = SimpleNamespace(
        _get_redis=AsyncMock(
            return_value=SimpleNamespace(get=AsyncMock(return_value=None))
        )
    )
    with patch(
        "api.routes.telephony.get_call_transfer_manager",
        new=AsyncMock(return_value=manager),
    ):
        with pytest.raises(HTTPException) as exc:
            await serve_ari_warm_whisper("transfer-1", signed)
    assert exc.value.status_code == 404
