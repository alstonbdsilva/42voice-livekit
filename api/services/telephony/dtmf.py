"""Call-scoped DTMF send/receive coordination.

Inbound Asterisk digits arrive on the ARI event process, which publishes
them to Redis. The API worker that owns the live pipeline subscribes and
injects ``InputDTMFFrame``s. Outbound digits prefer a provider-native
RFC 4733 path (ARI ``POST /channels/{id}/dtmf``) and otherwise queue
Pipecat ``OutputDTMFFrame``s so the transport can emit in-band tones.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any

import redis.asyncio as aioredis
from loguru import logger
from pipecat.audio.dtmf.types import KeypadEntry
from pipecat.frames.frames import InputDTMFFrame, OutputDTMFFrame

from api.constants import REDIS_URL
from api.db import db_client
from api.services.telephony.factory import get_telephony_provider_for_run
from api.services.workflow.tools.dtmf import (
    DtmfRuntimeConfig,
    DtmfValidationError,
    estimate_send_duration_secs,
    parse_dtmf_sequence,
)

DTMF_REDIS_CHANNEL_PREFIX = "dtmf:run:"

DigitHandler = Callable[[str], Awaitable[None]]

_run_handlers: dict[int, DigitHandler] = {}
_listener_task: asyncio.Task | None = None
_listener_lock = asyncio.Lock()
_redis_client: aioredis.Redis | None = None


def dtmf_channel_for_run(workflow_run_id: int) -> str:
    return f"{DTMF_REDIS_CHANNEL_PREFIX}{workflow_run_id}"


async def _get_redis() -> aioredis.Redis:
    global _redis_client
    if _redis_client is None:
        _redis_client = await aioredis.from_url(REDIS_URL, decode_responses=True)
    return _redis_client


async def publish_dtmf_digit(workflow_run_id: int | str, digit: str) -> None:
    """Publish one inbound DTMF digit for a live workflow run."""
    if not digit:
        return
    try:
        run_id = int(workflow_run_id)
    except (TypeError, ValueError):
        logger.warning(f"Ignoring DTMF publish for invalid run id {workflow_run_id!r}")
        return
    redis = await _get_redis()
    await redis.publish(
        dtmf_channel_for_run(run_id),
        json.dumps({"digit": digit, "workflow_run_id": run_id}),
    )


def register_dtmf_handler(workflow_run_id: int, handler: DigitHandler) -> None:
    _run_handlers[workflow_run_id] = handler


def unregister_dtmf_handler(workflow_run_id: int) -> None:
    _run_handlers.pop(workflow_run_id, None)


async def ensure_dtmf_listener() -> None:
    """Start the process-wide Redis subscriber if it is not already running."""
    global _listener_task
    async with _listener_lock:
        if _listener_task is None or _listener_task.done():
            _listener_task = asyncio.create_task(
                _listen_for_dtmf(), name="dtmf-redis-listener"
            )


async def _listen_for_dtmf() -> None:
    redis = await _get_redis()
    pubsub = redis.pubsub()
    await pubsub.psubscribe(f"{DTMF_REDIS_CHANNEL_PREFIX}*")
    logger.info("DTMF Redis listener subscribed")
    try:
        async for message in pubsub.listen():
            if message.get("type") not in {"pmessage", "message"}:
                continue
            payload = message.get("data")
            if not isinstance(payload, str):
                continue
            try:
                data = json.loads(payload)
            except json.JSONDecodeError:
                continue
            run_id = data.get("workflow_run_id")
            digit = data.get("digit")
            if not isinstance(run_id, int) or not isinstance(digit, str):
                continue
            handler = _run_handlers.get(run_id)
            if handler is None:
                continue
            try:
                await handler(digit)
            except Exception as exc:
                logger.error(f"DTMF handler failed for run {run_id}: {exc}")
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.error(f"DTMF Redis listener stopped: {exc}")
    finally:
        try:
            await pubsub.punsubscribe(f"{DTMF_REDIS_CHANNEL_PREFIX}*")
            await pubsub.close()
        except Exception as exc:
            logger.debug(f"DTMF Redis listener cleanup failed: {exc}")


async def inject_input_digit(task: Any, digit: str) -> None:
    """Queue an ``InputDTMFFrame`` onto a live pipeline worker."""
    try:
        button = KeypadEntry(digit)
    except ValueError:
        logger.warning(f"Ignoring unsupported inbound DTMF digit {digit!r}")
        return
    await task.queue_frame(InputDTMFFrame(button=button))


async def send_dtmf_for_engine(
    engine: Any,
    digits: str,
    config: DtmfRuntimeConfig,
) -> dict[str, Any]:
    """Send a DTMF sequence on the engine's live call."""
    try:
        tokens = parse_dtmf_sequence(digits)
    except DtmfValidationError as exc:
        return {"status": "error", "error": str(exc)}

    workflow_run_id = getattr(engine, "_workflow_run_id", None)
    organization_id = None
    if hasattr(engine, "_get_organization_id"):
        organization_id = await engine._get_organization_id()

    native_sent = False
    if workflow_run_id and organization_id:
        native_sent = await _try_native_send(
            workflow_run_id=workflow_run_id,
            organization_id=organization_id,
            tokens=tokens,
            config=config,
        )

    if not native_sent:
        queued = await _queue_pipeline_dtmf(engine, tokens, config)
        if not queued:
            return {
                "status": "error",
                "error": "DTMF sending is only available on a live telephony call.",
            }

    duration = estimate_send_duration_secs(
        tokens,
        digit_duration_ms=config.digit_duration_ms,
        inter_digit_gap_ms=config.inter_digit_gap_ms,
    )
    # Give the transport a brief cushion so the tool result returns after
    # the tones have been handed off, keeping the agent quiet meanwhile.
    await asyncio.sleep(min(duration + 0.15, 30.0))
    sent_digits = "".join(token.value for token in tokens if token.kind == "digit")
    return {
        "status": "success",
        "digits": sent_digits,
        "sequence": digits,
        "native": native_sent,
    }


async def _try_native_send(
    *,
    workflow_run_id: int,
    organization_id: int,
    tokens: list,
    config: DtmfRuntimeConfig,
) -> bool:
    try:
        run = await db_client.get_workflow_run(
            workflow_run_id, organization_id=organization_id
        )
        if not run:
            return False
        provider = await get_telephony_provider_for_run(run, organization_id)
        send_native = getattr(provider, "send_dtmf", None)
        if send_native is None:
            return False
        call_id = (run.gathered_context or {}).get("call_id") or ""
        if not call_id:
            return False
        return bool(
            await send_native(
                call_id,
                tokens,
                digit_duration_ms=config.digit_duration_ms,
                inter_digit_gap_ms=config.inter_digit_gap_ms,
            )
        )
    except Exception as exc:
        logger.warning(f"Native DTMF send unavailable: {exc}")
        return False


async def _queue_pipeline_dtmf(engine: Any, tokens: list, config: DtmfRuntimeConfig) -> bool:
    queue_frame = getattr(engine, "transport_output_queue_frame", None)
    if queue_frame is None:
        return False
    try:
        sink = queue_frame()
    except Exception:
        return False
    if sink is None:
        return False

    pending_digits: list[KeypadEntry] = []

    async def flush_digits() -> None:
        nonlocal pending_digits
        if not pending_digits:
            return
        await sink(OutputDTMFFrame(buttons=list(pending_digits)))
        pending_digits = []

    for token in tokens:
        if token.kind == "pause":
            await flush_digits()
            await asyncio.sleep(token.pause_secs)
            continue
        pending_digits.append(KeypadEntry(token.value))
        # Queue one digit at a time so inter-digit gaps stay audible to IVRs.
        await flush_digits()
        await asyncio.sleep(config.inter_digit_gap_ms / 1000.0)
    await flush_digits()
    return True
