"""DTMF digit parsing, validation, and runtime configuration.

Sending accepts keypad digits ``0-9``, ``*``, ``#``, plus pause characters
``w`` / ``W`` (0.5s) and ``,`` (2s). Receiving uses Pipecat's
``DTMFAggregator`` with a configurable idle timeout, terminator, and prefix.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal

from pipecat.audio.dtmf.types import KeypadEntry

DTMF_KEYPAD_CHARS = frozenset("0123456789*#")
DTMF_PAUSE_CHARS = frozenset("wW,")
MAX_DTMF_SEQUENCE_LENGTH = 64

DEFAULT_DTMF_SEND_ENABLED = False
DEFAULT_DTMF_RECEIVE_ENABLED = False
DEFAULT_DTMF_INTER_DIGIT_TIMEOUT_SECS = 2.0
DEFAULT_DTMF_TERMINATION_DIGIT = "#"
DEFAULT_DTMF_PREFIX = "DTMF: "
DEFAULT_DTMF_DIGIT_DURATION_MS = 250
DEFAULT_DTMF_INTER_DIGIT_GAP_MS = 100
MAX_DTMF_PREFIX_LENGTH = 32
MAX_DTMF_SEND_SECS = 45.0
DTMF_SEND_TOOL_TIMEOUT_SECS = 60.0

PAUSE_SECONDS = {
    "w": 0.5,
    "W": 0.5,
    ",": 2.0,
}

DtmfTokenKind = Literal["digit", "pause"]


class DtmfValidationError(ValueError):
    """Raised when a DTMF sequence cannot be sent."""


@dataclass(frozen=True)
class DtmfToken:
    """One parsed element of an outbound DTMF sequence."""

    kind: DtmfTokenKind
    value: str
    pause_secs: float = 0.0


@dataclass(frozen=True)
class DtmfRuntimeConfig:
    """Resolved per-call DTMF settings."""

    send_enabled: bool = DEFAULT_DTMF_SEND_ENABLED
    receive_enabled: bool = DEFAULT_DTMF_RECEIVE_ENABLED
    inter_digit_timeout_secs: float = DEFAULT_DTMF_INTER_DIGIT_TIMEOUT_SECS
    termination_digit: str = DEFAULT_DTMF_TERMINATION_DIGIT
    prefix: str = DEFAULT_DTMF_PREFIX
    digit_duration_ms: int = DEFAULT_DTMF_DIGIT_DURATION_MS
    inter_digit_gap_ms: int = DEFAULT_DTMF_INTER_DIGIT_GAP_MS

    @property
    def termination_entry(self) -> KeypadEntry | None:
        if not self.termination_digit:
            return None
        return KeypadEntry(self.termination_digit)


def parse_dtmf_sequence(sequence: str) -> list[DtmfToken]:
    """Validate and parse an outbound DTMF digit string.

    Whitespace is ignored so ``"1 2 3"`` is accepted. Pause characters stay
    in order so IVR waits such as ``"1w2#"`` keep their timing.
    """
    if not isinstance(sequence, str):
        raise DtmfValidationError("DTMF digits must be a string")

    compact = "".join(ch for ch in sequence if not ch.isspace())
    if not compact:
        raise DtmfValidationError("DTMF sequence is empty")
    if len(compact) > MAX_DTMF_SEQUENCE_LENGTH:
        raise DtmfValidationError(
            f"DTMF sequence must be at most {MAX_DTMF_SEQUENCE_LENGTH} characters"
        )

    tokens: list[DtmfToken] = []
    saw_digit = False
    for char in compact:
        if char in DTMF_KEYPAD_CHARS:
            tokens.append(DtmfToken(kind="digit", value=char))
            saw_digit = True
            continue
        if char in DTMF_PAUSE_CHARS:
            tokens.append(
                DtmfToken(kind="pause", value=char, pause_secs=PAUSE_SECONDS[char])
            )
            continue
        raise DtmfValidationError(
            f"Unsupported DTMF character {char!r}. Use 0-9, *, #, and pauses w, W, or comma."
        )

    if not saw_digit:
        raise DtmfValidationError("DTMF sequence must include at least one keypad digit")
    return tokens


def digits_only(tokens: Iterable[DtmfToken]) -> str:
    """Return keypad digits from a parsed sequence, dropping pauses."""
    return "".join(token.value for token in tokens if token.kind == "digit")


def estimate_send_duration_secs(
    tokens: Iterable[DtmfToken],
    *,
    digit_duration_ms: int = DEFAULT_DTMF_DIGIT_DURATION_MS,
    inter_digit_gap_ms: int = DEFAULT_DTMF_INTER_DIGIT_GAP_MS,
) -> float:
    """Estimate how long a parsed sequence will take to transmit."""
    total = 0.0
    digit_count = 0
    for token in tokens:
        if token.kind == "pause":
            total += token.pause_secs
            continue
        digit_count += 1
        total += digit_duration_ms / 1000.0
        total += inter_digit_gap_ms / 1000.0
    if digit_count:
        total -= inter_digit_gap_ms / 1000.0
    return max(total, 0.0)


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "1", "yes", "on"}:
            return True
        if lowered in {"false", "0", "no", "off"}:
            return False
    return default


def _as_float(value: Any, default: float, *, minimum: float, maximum: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return min(max(parsed, minimum), maximum)


def _as_int(value: Any, default: int, *, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return min(max(parsed, minimum), maximum)


def sanitize_dtmf_prefix(value: Any, default: str = DEFAULT_DTMF_PREFIX) -> str:
    """Keep a short, single-line prefix safe to insert into the system prompt."""
    if not isinstance(value, str):
        return default
    cleaned = "".join(ch for ch in value if ch.isprintable() and ch not in "\r\n\t")
    cleaned = cleaned[:MAX_DTMF_PREFIX_LENGTH]
    return cleaned or default


def mask_dtmf_digits(value: str | None) -> str:
    """Return a log-safe placeholder that does not reveal keypad digits."""
    if not value:
        return "<empty>"
    return f"<{len(value)} digits>"


def _as_termination_digit(value: Any, default: str) -> str:
    if value is None:
        return default
    if not isinstance(value, str):
        return default
    stripped = value.strip()
    if stripped == "":
        return ""
    if stripped in {"#", "*"}:
        return stripped
    return default


def resolve_dtmf_runtime_config(
    workflow_configurations: dict[str, Any] | None = None,
    tool_configs: Iterable[dict[str, Any]] | None = None,
) -> DtmfRuntimeConfig:
    """Merge agent settings with any attached DTMF tool configs.

    Agent-level send and receive switches are the master toggles. An attached
    DTMF tool can narrow those switches, but it cannot turn a disabled
    direction back on. Tool timeout, terminator, and prefix override the
    agent defaults when present.
    """
    configs = workflow_configurations or {}
    send_enabled = _as_bool(
        configs.get("dtmf_send_enabled"), DEFAULT_DTMF_SEND_ENABLED
    )
    receive_enabled = _as_bool(
        configs.get("dtmf_receive_enabled"), DEFAULT_DTMF_RECEIVE_ENABLED
    )
    timeout = _as_float(
        configs.get("dtmf_inter_digit_timeout_secs"),
        DEFAULT_DTMF_INTER_DIGIT_TIMEOUT_SECS,
        minimum=0.3,
        maximum=10.0,
    )
    termination = _as_termination_digit(
        configs.get("dtmf_termination_digit"), DEFAULT_DTMF_TERMINATION_DIGIT
    )
    prefix = sanitize_dtmf_prefix(configs.get("dtmf_prefix"))
    digit_duration_ms = _as_int(
        configs.get("dtmf_digit_duration_ms"),
        DEFAULT_DTMF_DIGIT_DURATION_MS,
        minimum=70,
        maximum=1000,
    )
    gap_ms = _as_int(
        configs.get("dtmf_inter_digit_gap_ms"),
        DEFAULT_DTMF_INTER_DIGIT_GAP_MS,
        minimum=50,
        maximum=2000,
    )

    tool_list = [cfg for cfg in (tool_configs or ()) if isinstance(cfg, dict)]
    if tool_list:
        # Tools may disable a direction the agent enabled, but they cannot
        # re-enable a direction the agent turned off.
        if send_enabled and not any(
            _as_bool(cfg.get("enable_send"), True) for cfg in tool_list
        ):
            send_enabled = False
        if receive_enabled and not any(
            _as_bool(cfg.get("enable_receive"), True) for cfg in tool_list
        ):
            receive_enabled = False

    for tool_config in tool_list:
        if "inter_digit_timeout_secs" in tool_config:
            timeout = _as_float(
                tool_config.get("inter_digit_timeout_secs"),
                timeout,
                minimum=0.3,
                maximum=10.0,
            )
        if "termination_digit" in tool_config:
            termination = _as_termination_digit(
                tool_config.get("termination_digit"), termination
            )
        if "prefix" in tool_config:
            prefix = sanitize_dtmf_prefix(tool_config.get("prefix"), prefix)
        if "digit_duration_ms" in tool_config:
            digit_duration_ms = _as_int(
                tool_config.get("digit_duration_ms"),
                digit_duration_ms,
                minimum=70,
                maximum=1000,
            )
        if "inter_digit_gap_ms" in tool_config:
            gap_ms = _as_int(
                tool_config.get("inter_digit_gap_ms"),
                gap_ms,
                minimum=50,
                maximum=2000,
            )

    return DtmfRuntimeConfig(
        send_enabled=send_enabled,
        receive_enabled=receive_enabled,
        inter_digit_timeout_secs=timeout,
        termination_digit=termination,
        prefix=prefix,
        digit_duration_ms=digit_duration_ms,
        inter_digit_gap_ms=gap_ms,
    )


def dtmf_prompt_guidance(config: DtmfRuntimeConfig) -> str | None:
    """Return system-prompt guidance when DTMF send or receive is enabled."""
    if not config.send_enabled and not config.receive_enabled:
        return None

    terminator = (
        f" A sequence is complete when it ends with {config.termination_digit}."
        if config.termination_digit
        else " A sequence is complete after a short pause."
    )
    parts = ["DTMF / KEYPAD INSTRUCTIONS:"]
    if config.receive_enabled:
        parts.append(
            "When the caller presses keys on their phone keypad, you will receive "
            f'a message like "{config.prefix}1234{config.termination_digit}". '
            "Treat that as keypad input, not speech. Use it for PINs, account "
            f"numbers, verification codes, and menu choices.{terminator}"
        )
    if config.send_enabled:
        parts.append(
            "To navigate an IVR, dial an extension, or press a menu option, call "
            "send_dtmf with the digit sequence. Stay silent until that tool "
            "returns. Supported keys are 0-9, *, and #. Use w, W, or comma for pauses."
        )
    return " ".join(parts)


def get_send_dtmf_tool_schema(
    *,
    name: str = "send_dtmf",
    description: str | None = None,
) -> dict[str, Any]:
    """LLM function schema for outbound DTMF."""
    return {
        "name": name,
        "description": description
        or (
            "Send DTMF keypad tones on the live call to navigate an IVR, dial an "
            "extension, or press a menu option. Pass digits 0-9, *, #, and optional "
            "pauses (w, W, or comma). Do not speak while tones are being sent."
        ),
        "properties": {
            "digits": {
                "type": "string",
                "description": (
                    "Keypad sequence to send, for example '1', '123#', or '1w2'. "
                    "Allowed characters: 0-9, *, #, w, W, comma."
                ),
            }
        },
        "required": ["digits"],
    }
