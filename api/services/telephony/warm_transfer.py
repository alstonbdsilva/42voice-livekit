"""Shared helpers for cold vs warm call-transfer behavior.

Warm transfer keeps the caller on hold while the destination is dialed,
plays a whisper/briefing to the destination only, and waits for an explicit
DTMF accept before bridging. Voicemail and unanswered confirmation time out
instead of connecting the caller.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import io
import re
import tempfile
import time
import wave
from pathlib import Path
from typing import Any, Dict, Optional
from xml.sax.saxutils import escape

from loguru import logger

from api.services.telephony.transfer_event_protocol import (
    TransferContext,
    TransferEvent,
    TransferEventType,
)
from api.utils.template_renderer import render_template

TRANSFER_MODE_COLD = "cold"
TRANSFER_MODE_WARM = "warm"

DEFAULT_ACCEPT_DIGIT = "1"
DEFAULT_DECLINE_DIGIT = "2"
DEFAULT_CONFIRMATION_TIMEOUT_SECONDS = 15
MIN_CONFIRMATION_TIMEOUT_SECONDS = 5
MAX_CONFIRMATION_TIMEOUT_SECONDS = 60
WARM_TRANSFER_WAIT_BUFFER_SECONDS = 10
MAX_CALLER_SUMMARY_CHARS = 300
MAX_WHISPER_MESSAGE_CHARS = 600
WHISPER_TTS_TIMEOUT_SECONDS = 10
WHISPER_AUDIO_TTL_SECONDS = 120
TRANSFER_TOKEN_TTL_SECONDS = 300

DEFAULT_WHISPER_MESSAGE = (
    "Incoming transfer{{caller_summary}}. "
    "Press 1 to accept the call, or press 2 to decline."
)

WARM_RESOLVER_STRIP_KEYS = ("caller_summary", "reason", "whisper_message")

WARM_KWARG_KEYS = (
    "transfer_mode",
    "whisper_message",
    "accept_digit",
    "decline_digit",
    "confirmation_timeout",
)

FAILURE_MESSAGES = {
    "declined": (
        "The person declined the transfer. Apologize to the caller, then offer "
        "to take a message or arrange a callback."
    ),
    "unconfirmed_timeout": (
        "The destination did not confirm the transfer. This often means "
        "voicemail or an unavailable person. Apologize to the caller, then "
        "offer to take a message or arrange a callback."
    ),
    "no_answer": (
        "The transfer call was not answered. The person may be busy or "
        "unavailable right now. Apologize to the caller, then offer to take "
        "a message or arrange a callback."
    ),
    "busy": (
        "The transfer destination is busy. Apologize to the caller, then "
        "offer to take a message or arrange a callback."
    ),
    "failed": (
        "The transfer could not be completed. Apologize to the caller, then "
        "offer to take a message or arrange a callback."
    ),
    "call_failed": (
        "The transfer call failed to connect. Apologize to the caller, then "
        "offer to take a message or arrange a callback."
    ),
    "timeout": (
        "The transfer timed out before the destination accepted. Apologize "
        "to the caller, then offer to take a message or arrange a callback."
    ),
}

_DIGIT_RE = re.compile(r"^[0-9*#]$")


def normalize_transfer_mode(value: Any) -> str:
    mode = str(value or TRANSFER_MODE_COLD).strip().lower()
    if mode == TRANSFER_MODE_WARM:
        return TRANSFER_MODE_WARM
    return TRANSFER_MODE_COLD


def is_warm_transfer_mode(value: Any) -> bool:
    return normalize_transfer_mode(value) == TRANSFER_MODE_WARM


def is_warm_context(context: Optional[TransferContext]) -> bool:
    return bool(context) and is_warm_transfer_mode(
        getattr(context, "transfer_mode", TRANSFER_MODE_COLD)
    )


def clamp_confirmation_timeout(value: Any) -> int:
    try:
        timeout = int(value)
    except (TypeError, ValueError):
        timeout = DEFAULT_CONFIRMATION_TIMEOUT_SECONDS
    return min(
        max(timeout, MIN_CONFIRMATION_TIMEOUT_SECONDS),
        MAX_CONFIRMATION_TIMEOUT_SECONDS,
    )


def normalize_digit(value: Any, default: str) -> str:
    digit = str(value or default).strip()
    if _DIGIT_RE.match(digit):
        return digit
    return default


def pop_warm_transfer_kwargs(kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """Remove warm-transfer kwargs so they are not forwarded to carrier APIs."""
    extracted = {}
    for key in WARM_KWARG_KEYS:
        if key in kwargs:
            extracted[key] = kwargs.pop(key)
    return extracted


def warm_wait_timeout_seconds(
    ring_timeout: int, confirmation_timeout: int
) -> float:
    return float(ring_timeout) + float(confirmation_timeout) + float(
        WARM_TRANSFER_WAIT_BUFFER_SECONDS
    )


def _context_render_vars(
    call_context_vars: Optional[Dict[str, Any]],
    gathered_context_vars: Optional[Dict[str, Any]],
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    initial = dict(call_context_vars or {})
    gathered = dict(gathered_context_vars or {})
    render_context: Dict[str, Any] = {
        **initial,
        **gathered,
        "initial_context": initial,
        "gathered_context": gathered,
    }
    if extra:
        render_context.update(extra)
    return render_context


def sanitize_plain_text(raw: Any, max_chars: int) -> str:
    text = str(raw or "")
    text = text.replace("{{", "").replace("}}", "")
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
    text = " ".join(text.split())
    return text[:max_chars].strip()


def format_caller_summary(raw: Any) -> str:
    text = sanitize_plain_text(raw, MAX_CALLER_SUMMARY_CHARS)
    if not text:
        return ""
    if text[0] in {",", ".", ":", ";", "-", " "}:
        return text
    return f" {text}"


def render_whisper_message(
    *,
    template: Optional[str],
    caller_summary: Optional[str] = None,
    live_whisper_message: Optional[str] = None,
    accept_digit: str = DEFAULT_ACCEPT_DIGIT,
    decline_digit: str = DEFAULT_DECLINE_DIGIT,
    call_context_vars: Optional[Dict[str, Any]] = None,
    gathered_context_vars: Optional[Dict[str, Any]] = None,
) -> str:
    """Render the admin-configured briefing and insert a plain-text summary.

    Model-supplied ``live_whisper_message`` is ignored so a caller cannot
    replace the configured template or inject ``{{...}}`` placeholders.
    """
    del live_whisper_message
    summary = format_caller_summary(caller_summary)
    sentinel = "___CALLER_SUMMARY___"
    extra = {
        "caller_summary": sentinel,
        "accept_digit": accept_digit,
        "decline_digit": decline_digit,
    }
    source = (template or DEFAULT_WHISPER_MESSAGE).strip() or DEFAULT_WHISPER_MESSAGE
    rendered = render_template(
        source, _context_render_vars(call_context_vars, gathered_context_vars, extra)
    )
    message = str(rendered or "").strip() or DEFAULT_WHISPER_MESSAGE
    if sentinel in message:
        message = message.replace(sentinel, summary)
    elif summary:
        message = f"{message.rstrip()} {summary.strip()}".strip()
    confirmation_hint = (
        f"Press {accept_digit} to accept the call, or press {decline_digit} to decline."
    )
    if confirmation_hint.lower() not in message.lower() and (
        f"press {accept_digit}" not in message.lower()
    ):
        message = f"{message.rstrip('.')} . {confirmation_hint}".replace(" .", ".")
    return sanitize_plain_text(message, MAX_WHISPER_MESSAGE_CHARS) or DEFAULT_WHISPER_MESSAGE


def strip_warm_resolver_arguments(arguments: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    cleaned = dict(arguments or {})
    for key in WARM_RESOLVER_STRIP_KEYS:
        cleaned.pop(key, None)
    return cleaned


def destination_leg_matches(
    context: Optional[TransferContext], callback_id: Optional[str]
) -> bool:
    """Return True when the callback belongs to the stored destination leg."""
    if not context:
        return False
    callback = str(callback_id or "").strip()
    stored = str(context.call_sid or "").strip()
    if not stored:
        return bool(callback)
    if not callback:
        return False
    return hmac.compare_digest(stored, callback)


def _transfer_token_secret() -> Optional[bytes]:
    from api.constants import TELEPHONY_WS_TOKEN_SECRET, VOICE42_DEVOPS_SECRET

    secret = TELEPHONY_WS_TOKEN_SECRET or VOICE42_DEVOPS_SECRET
    if not secret:
        return None
    return str(secret).encode("utf-8")


def mint_transfer_token(
    transfer_id: str,
    purpose: str,
    ttl_seconds: int = TRANSFER_TOKEN_TTL_SECONDS,
) -> str:
    secret = _transfer_token_secret()
    if not secret:
        return ""
    expiry = int(time.time()) + max(int(ttl_seconds), 1)
    payload = f"{purpose}:{transfer_id}:{expiry}".encode("utf-8")
    digest = hmac.new(secret, payload, hashlib.sha256).hexdigest()
    return f"{expiry}.{digest}"


def verify_transfer_token(
    transfer_id: str,
    purpose: str,
    token: Optional[str],
) -> bool:
    secret = _transfer_token_secret()
    if not secret or not token or "." not in token:
        return False
    expiry_text, digest = token.split(".", 1)
    try:
        expiry = int(expiry_text)
    except ValueError:
        return False
    if expiry < int(time.time()):
        return False
    payload = f"{purpose}:{transfer_id}:{expiry}".encode("utf-8")
    expected = hmac.new(secret, payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, digest)


def append_transfer_token(url: str, transfer_id: str, purpose: str) -> str:
    token = mint_transfer_token(transfer_id, purpose)
    if not token:
        return url
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}token={token}"


def mask_digit(digit: Any) -> str:
    return "*" if str(digit or "").strip() else ""


def failure_message(reason: Optional[str]) -> str:
    if not reason:
        return FAILURE_MESSAGES["failed"]
    return FAILURE_MESSAGES.get(reason, FAILURE_MESSAGES["failed"])


def xml_escape(value: str) -> str:
    return escape(value or "", {'"': "&quot;", "'": "&apos;"})


def twilio_gather_twiml(
    *,
    whisper_message: str,
    action_url: str,
    timeout_url: str,
    confirmation_timeout: int,
) -> str:
    timeout = clamp_confirmation_timeout(confirmation_timeout)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
    <Gather numDigits="1" timeout="{timeout}" action="{xml_escape(action_url)}" method="POST">
        <Say voice="alice">{xml_escape(whisper_message)}</Say>
    </Gather>
    <Redirect method="POST">{xml_escape(timeout_url)}</Redirect>
</Response>"""


def twilio_conference_twiml(conference_name: str) -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
    <Say voice="alice">Connecting you now.</Say>
    <Dial>
        <Conference endConferenceOnExit="true">{xml_escape(conference_name)}</Conference>
    </Dial>
</Response>"""


def twilio_hangup_twiml(message: Optional[str] = None) -> str:
    say = f"<Say voice=\"alice\">{xml_escape(message)}</Say>" if message else ""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
    {say}
    <Hangup/>
</Response>"""


def plivo_style_gather_xml(
    *,
    whisper_message: str,
    action_url: str,
    confirmation_timeout: int,
    speak_voice: Optional[str] = None,
) -> str:
    timeout = clamp_confirmation_timeout(confirmation_timeout)
    voice_attr = f' voice="{xml_escape(speak_voice)}"' if speak_voice else ""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
    <GetDigits action="{xml_escape(action_url)}" method="POST" timeout="{timeout}" numDigits="1" retries="1">
        <Speak{voice_attr}>{xml_escape(whisper_message)}</Speak>
    </GetDigits>
    <Speak{voice_attr}>No confirmation received. Goodbye.</Speak>
    <Hangup/>
</Response>"""


def plivo_style_conference_xml(
    conference_name: str, speak_voice: Optional[str] = None
) -> str:
    voice_attr = f' voice="{xml_escape(speak_voice)}"' if speak_voice else ""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
    <Speak{voice_attr}>Connecting you now.</Speak>
    <Conference endConferenceOnExit="true">{xml_escape(conference_name)}</Conference>
</Response>"""


def plivo_style_hangup_xml() -> str:
    return '<?xml version="1.0" encoding="UTF-8"?><Response><Hangup/></Response>'


def classify_confirmation_digit(
    digits: Optional[str],
    *,
    accept_digit: str,
    decline_digit: str,
) -> str:
    pressed = str(digits or "").strip()
    if pressed == accept_digit:
        return "accepted"
    if pressed == decline_digit:
        return "declined"
    if not pressed:
        return "unconfirmed_timeout"
    return "invalid"


def accepted_event(
    context: TransferContext, destination_call_sid: Optional[str]
) -> TransferEvent:
    return TransferEvent(
        type=TransferEventType.DESTINATION_ANSWERED,
        transfer_id=context.transfer_id,
        original_call_sid=context.original_call_sid,
        transfer_call_sid=destination_call_sid or context.call_sid,
        conference_name=context.conference_name,
        message="Transfer destination accepted — connecting calls.",
        status="success",
        action="destination_answered",
    )


def failed_event(
    context: Optional[TransferContext],
    *,
    transfer_id: str,
    destination_call_sid: Optional[str],
    reason: str,
    message: Optional[str] = None,
) -> TransferEvent:
    return TransferEvent(
        type=TransferEventType.TRANSFER_FAILED,
        transfer_id=transfer_id,
        original_call_sid=context.original_call_sid if context else "",
        transfer_call_sid=destination_call_sid,
        conference_name=context.conference_name if context else None,
        message=message or failure_message(reason),
        status="transfer_failed",
        action="transfer_failed",
        reason=reason,
        end_call=True,
    )


async def publish_warm_accept(manager, context: TransferContext, call_sid: str) -> bool:
    if not await manager.claim_transfer_step(context.transfer_id, "transfer_completed"):
        return False
    await manager.claim_transfer_step(context.transfer_id, "destination_answered")
    context.confirmation_status = "accepted"
    if call_sid:
        context.call_sid = call_sid
    await manager.store_transfer_context(context)
    await manager.publish_transfer_event(accepted_event(context, call_sid))
    await delete_whisper_audio(manager, context.transfer_id)
    return True


async def publish_warm_failure(
    manager,
    context: Optional[TransferContext],
    *,
    transfer_id: str,
    call_sid: Optional[str],
    reason: str,
    message: Optional[str] = None,
) -> bool:
    if context and context.confirmation_status == "accepted":
        return False
    if not await manager.claim_transfer_step(transfer_id, "transfer_completed"):
        return False
    await manager.claim_transfer_step(transfer_id, "failure_reported")
    if context:
        context.confirmation_status = reason
        await manager.store_transfer_context(context)
    await manager.publish_transfer_event(
        failed_event(
            context,
            transfer_id=transfer_id,
            destination_call_sid=call_sid,
            reason=reason,
            message=message,
        )
    )
    await delete_whisper_audio(manager, transfer_id)
    return True


def _silent_whisper_wav() -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(8000)
        wav_file.writeframes(b"\x00\x00" * 8000)
    return buffer.getvalue()


async def synthesize_whisper_wav(text: str) -> bytes:
    """Generate an 8kHz mono WAV for ARI playback without blocking the event loop."""
    cleaned = sanitize_plain_text(text, MAX_WHISPER_MESSAGE_CHARS) or DEFAULT_WHISPER_MESSAGE
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            wav_path = Path(tmpdir) / "whisper.wav"
            process = await asyncio.create_subprocess_exec(
                "espeak-ng",
                "-w",
                str(wav_path),
                "-s",
                "140",
                "-v",
                "en",
                "--",
                cleaned,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                await asyncio.wait_for(
                    process.communicate(), timeout=WHISPER_TTS_TIMEOUT_SECONDS
                )
            except asyncio.TimeoutError:
                process.kill()
                await process.communicate()
                raise
            if process.returncode == 0:
                audio = wav_path.read_bytes()
                if audio:
                    return audio
    except Exception as exc:
        logger.warning(f"Warm-transfer TTS synthesis failed: {exc}")

    return _silent_whisper_wav()


async def delete_whisper_audio(manager, transfer_id: str) -> None:
    try:
        redis = await manager._get_redis()
        from api.services.telephony.transfer_event_protocol import TransferRedisChannels

        await redis.delete(TransferRedisChannels.warm_whisper_audio_key(transfer_id))
    except Exception as exc:
        logger.warning(f"Failed to delete warm whisper audio for {transfer_id}: {exc}")
