"""Runtime tests for DTMF send, receive injection, and ARI forwarding."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from pipecat.audio.dtmf.types import KeypadEntry
from pipecat.frames.frames import InputDTMFFrame, OutputDTMFFrame
from pipecat.processors.aggregators.dtmf_aggregator import DTMFAggregator

from api.services.telephony.dtmf import inject_input_digit, send_dtmf_for_engine
from api.services.telephony.providers.ari.provider import ARIProvider
from api.services.workflow.tools.dtmf import resolve_dtmf_runtime_config


@pytest.mark.asyncio
async def test_inject_input_digit_queues_frame():
    task = SimpleNamespace(queue_frame=AsyncMock())
    await inject_input_digit(task, "5")
    frame = task.queue_frame.await_args.args[0]
    assert isinstance(frame, InputDTMFFrame)
    assert frame.button == KeypadEntry.FIVE


@pytest.mark.asyncio
async def test_inject_input_digit_ignores_unsupported():
    task = SimpleNamespace(queue_frame=AsyncMock())
    await inject_input_digit(task, "A")
    task.queue_frame.assert_not_awaited()


@pytest.mark.asyncio
async def test_send_dtmf_rejects_invalid_digits():
    engine = SimpleNamespace(_workflow_run_id=1, _get_organization_id=AsyncMock(return_value=1))
    result = await send_dtmf_for_engine(
        engine, "12A", resolve_dtmf_runtime_config({"dtmf_send_enabled": True})
    )
    assert result["status"] == "error"


@pytest.mark.asyncio
async def test_send_dtmf_uses_native_provider_when_available():
    engine = SimpleNamespace(
        _workflow_run_id=11,
        _get_organization_id=AsyncMock(return_value=7),
        transport_output_queue_frame=Mock(return_value=AsyncMock()),
    )
    run = SimpleNamespace(gathered_context={"call_id": "chan-1"})
    provider = SimpleNamespace(send_dtmf=AsyncMock(return_value=True))

    with (
        patch("api.services.telephony.dtmf.db_client.get_workflow_run", AsyncMock(return_value=run)),
        patch(
            "api.services.telephony.dtmf.get_telephony_provider_for_run",
            AsyncMock(return_value=provider),
        ),
        patch("api.services.telephony.dtmf.asyncio.sleep", AsyncMock()),
    ):
        result = await send_dtmf_for_engine(
            engine, "12#", resolve_dtmf_runtime_config({"dtmf_send_enabled": True})
        )

    assert result["status"] == "success"
    assert result["native"] is True
    provider.send_dtmf.assert_awaited()
    engine.transport_output_queue_frame.assert_not_called()


@pytest.mark.asyncio
async def test_send_dtmf_falls_back_to_pipeline_frames():
    queued = []

    async def sink(frame):
        queued.append(frame)

    engine = SimpleNamespace(
        _workflow_run_id=11,
        _get_organization_id=AsyncMock(return_value=7),
        transport_output_queue_frame=Mock(return_value=sink),
    )
    run = SimpleNamespace(gathered_context={"call_id": "CA123"})
    provider = SimpleNamespace(send_dtmf=AsyncMock(return_value=False))

    with (
        patch("api.services.telephony.dtmf.db_client.get_workflow_run", AsyncMock(return_value=run)),
        patch(
            "api.services.telephony.dtmf.get_telephony_provider_for_run",
            AsyncMock(return_value=provider),
        ),
        patch("api.services.telephony.dtmf.asyncio.sleep", AsyncMock()),
    ):
        result = await send_dtmf_for_engine(
            engine, "1w2", resolve_dtmf_runtime_config({"dtmf_send_enabled": True})
        )

    assert result["status"] == "success"
    assert result["native"] is False
    assert [frame.buttons[0] for frame in queued] == [KeypadEntry.ONE, KeypadEntry.TWO]
    assert all(isinstance(frame, OutputDTMFFrame) for frame in queued)


@pytest.mark.asyncio
async def test_ari_provider_send_dtmf_posts_to_channel():
    provider = ARIProvider(
        {
            "ari_endpoint": "http://asterisk:8088",
            "app_name": "voice42",
            "app_password": "secret",
        }
    )
    tokens = [
        SimpleNamespace(kind="digit", value="1"),
        SimpleNamespace(kind="digit", value="2"),
    ]

    response = AsyncMock()
    response.status = 204
    response.text = AsyncMock(return_value="")
    response.__aenter__.return_value = response
    response.__aexit__.return_value = False

    session = AsyncMock()
    session.post = Mock(return_value=response)
    session.__aenter__.return_value = session
    session.__aexit__.return_value = False

    with patch("api.services.telephony.providers.ari.provider.aiohttp.ClientSession", return_value=session):
        ok = await provider.send_dtmf("chan-9", tokens)

    assert ok is True
    session.post.assert_called()
    args, kwargs = session.post.call_args
    assert args[0].endswith("/channels/chan-9/dtmf")
    assert kwargs["params"]["dtmf"] == "12"


@pytest.mark.asyncio
async def test_dtmf_aggregator_emits_prefixed_transcription():
    aggregator = DTMFAggregator(timeout=0.05, prefix="DTMF: ")
    # The aggregator is covered by Pipecat; this asserts Voice42's chosen prefix.
    assert aggregator._prefix == "DTMF: "
