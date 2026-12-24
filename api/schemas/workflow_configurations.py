import re
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from api.constants import (
    MAX_TEXT_CHAT_INACTIVITY_TIMEOUT_SECONDS,
    MIN_TEXT_CHAT_INACTIVITY_TIMEOUT_SECONDS,
    TEXT_CHAT_INACTIVITY_TIMEOUT_SECONDS,
)

DEFAULT_MAX_CALL_DURATION_SECONDS = 300
# Hard ceiling on configurable call duration. Must stay <= the concurrency
# rate limiter's stale_call_timeout (20 min): a call running past that has
# its slot purged as stale and the org concurrency limit under-counts.
MAX_CALL_DURATION_SECONDS = 1200
DEFAULT_MAX_USER_IDLE_TIMEOUT_SECONDS = 10.0
DEFAULT_SMART_TURN_STOP_SECS = 2.0
DEFAULT_TURN_START_STRATEGY = "default"
DEFAULT_TURN_START_MIN_WORDS = 3
DEFAULT_TURN_STOP_STRATEGY = "transcription"
# Seconds the plain timer waits, after VAD stop, for the caller to carry on.
DEFAULT_USER_SPEECH_TIMEOUT = 0.6
# Written into every newly created agent. The DEFAULT_* values above still
# decide what an agent without these keys does, so existing agents keep theirs.
NEW_AGENT_TURN_CONFIGURATION = {
    "turn_stop_strategy": "turn_analyzer",
    "smart_turn_stop_secs": 1.2,
}
DEFAULT_CONTEXT_COMPACTION_ENABLED = False
MAX_CALL_REPORT_EMAILS = 10
MAX_CALL_REPORT_EMAIL_LENGTH = 254
# Deliberately simple: one "@", no spaces, a dot in the domain.
REPORT_EMAIL_PATTERN = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$")
MAX_CALL_DISPOSITIONS = 50
MAX_CALL_DISPOSITION_CODE_LENGTH = 64
MAX_CALL_DISPOSITION_DESCRIPTION_LENGTH = 1_000
MAX_CALL_DISPOSITION_DESCRIPTIONS_TOTAL_LENGTH = 4_000


class CallDispositionOption(BaseModel):
    """One business outcome the terminal classifier may select."""

    code: str = Field(
        min_length=1,
        max_length=MAX_CALL_DISPOSITION_CODE_LENGTH,
        pattern=r"^[A-Za-z][A-Za-z0-9_-]*$",
        description="Stable code recorded when this outcome is selected.",
    )
    description: str = Field(
        min_length=1,
        max_length=MAX_CALL_DISPOSITION_DESCRIPTION_LENGTH,
        description="Business criteria for selecting this disposition.",
    )

    @field_validator("code", "description", mode="before")
    @classmethod
    def strip_text(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


DEFAULT_CALL_DISPOSITION_OPTIONS: tuple[CallDispositionOption, ...] = (
    CallDispositionOption(
        code="qualified",
        description="The call achieved the workflow's primary goal.",
    ),
    CallDispositionOption(
        code="not_interested",
        description="The person clearly declined the offer or said they are not interested.",
    ),
    CallDispositionOption(
        code="wrong_number",
        description="The call reached the wrong person or an incorrect phone number.",
    ),
    CallDispositionOption(
        code="voicemail_detected",
        description="The call reached voicemail or an answering machine instead of a person.",
    ),
    CallDispositionOption(
        code="do_not_call",
        description="The person explicitly asked not to be contacted again.",
    ),
    CallDispositionOption(
        code="callback_requested",
        description="The person asked to be contacted again at a later time.",
    ),
)


def get_default_call_disposition_options() -> list[CallDispositionOption]:
    """Return fresh copies of the built-in terminal outcome catalog."""
    return [option.model_copy(deep=True) for option in DEFAULT_CALL_DISPOSITION_OPTIONS]


class ExternalPBXFieldMapping(BaseModel):
    """Map one gathered-context value to a provider-native field."""

    context_path: str = Field(min_length=1, max_length=255)
    destination_field: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")

    @field_validator("context_path", mode="before")
    @classmethod
    def strip_context_path(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("destination_field", mode="before")
    @classmethod
    def strip_destination_field(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


# Extra lead fields to capture from the inbound INVITE, named without the
# provider's header prefix (``first_name`` -> ``X-VICIDIAL-first_name``). Each
# entry costs one ARI round trip during call setup, so the set is configured
# explicitly per workflow rather than enumerated off the INVITE.
MAX_EXTERNAL_PBX_LEAD_HEADERS = 50

ExternalPBXLeadHeader = Annotated[
    str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
]


class AmbientNoiseConfigurationDefaults(BaseModel):
    model_config = ConfigDict(extra="allow")

    enabled: bool = False
    volume: float = 0.3


class AgentVoiceSelection(BaseModel):
    """An ElevenLabs voice picked for one agent."""

    provider: Literal["elevenlabs"] = "elevenlabs"
    voice_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    voice_name: str | None = Field(default=None, max_length=200)
    # The range ElevenLabs accepts.
    speed: float = Field(default=1.0, ge=0.7, le=1.2)


class WorkflowConfigurationDefaults(BaseModel):
    model_config = ConfigDict(extra="allow")

    @model_validator(mode="before")
    @classmethod
    def _treat_null_as_unset(cls, data):
        # Stored configs (and older clients) carry explicit JSON nulls for
        # keys the user never configured; dropping them lets the field
        # defaults apply instead of failing validation.
        if isinstance(data, dict):
            return {k: v for k, v in data.items() if v is not None}
        return data

    ambient_noise_configuration: AmbientNoiseConfigurationDefaults = Field(
        default_factory=AmbientNoiseConfigurationDefaults
    )
    max_call_duration: int = Field(
        default=DEFAULT_MAX_CALL_DURATION_SECONDS,
        gt=0,
        le=MAX_CALL_DURATION_SECONDS,
    )
    max_user_idle_timeout: float = DEFAULT_MAX_USER_IDLE_TIMEOUT_SECONDS
    smart_turn_stop_secs: float = DEFAULT_SMART_TURN_STOP_SECS
    turn_start_strategy: Literal["default", "min_words"] = DEFAULT_TURN_START_STRATEGY
    turn_start_min_words: int = DEFAULT_TURN_START_MIN_WORDS
    turn_stop_strategy: Literal["transcription", "turn_analyzer"] = (
        DEFAULT_TURN_STOP_STRATEGY
    )
    user_speech_timeout: float = Field(
        default=DEFAULT_USER_SPEECH_TIMEOUT, ge=0.1, le=3.0
    )
    dictionary: str = ""
    context_compaction_enabled: bool = DEFAULT_CONTEXT_COMPACTION_ENABLED
    call_dispositions: list[CallDispositionOption] = Field(
        default_factory=list,
        max_length=MAX_CALL_DISPOSITIONS,
        description=(
            "Allowed business outcomes for terminal call classification. Each "
            "entry defines the exact stored code and the criteria for selecting it."
        ),
    )
    text_chat_inactivity_timeout_seconds: int = Field(
        default=TEXT_CHAT_INACTIVITY_TIMEOUT_SECONDS,
        ge=MIN_TEXT_CHAT_INACTIVITY_TIMEOUT_SECONDS,
        le=MAX_TEXT_CHAT_INACTIVITY_TIMEOUT_SECONDS,
    )
    external_pbx_field_mappings: list[ExternalPBXFieldMapping] = Field(
        default_factory=list,
        max_length=100,
    )
    external_pbx_lead_headers: list[ExternalPBXLeadHeader] = Field(
        default_factory=list,
        max_length=MAX_EXTERNAL_PBX_LEAD_HEADERS,
    )
    call_report_emails: list[str] = Field(
        default_factory=list,
        max_length=MAX_CALL_REPORT_EMAILS,
        description=(
            "Extra addresses that receive the post-call report email, in "
            "addition to the agent owner."
        ),
    )

    call_report_outbound: bool = Field(
        default=False,
        description=(
            "Also email the post-call report for outbound calls. Inbound calls "
            "are always reported."
        ),
    )

    agent_voice: AgentVoiceSelection | None = Field(
        default=None,
        description=(
            "ElevenLabs voice for this agent. Unset => the platform's default "
            "voice setup."
        ),
    )
    language: str | None = Field(
        default=None,
        pattern=r"^(multi|[A-Za-z]{2,3}(-[A-Za-z]{2})?)$",
        description=(
            "Language this agent listens and speaks in: a code such as 'en', "
            "'en-IN' or 'hi-IN', or 'multi' to follow the caller's language. "
            "Unset => the platform default (English)."
        ),
    )
    supported_languages: list[
        Annotated[str, Field(pattern=r"^[A-Za-z]{2,3}(-[A-Za-z]{2})?$")]
    ] | None = Field(
        default=None,
        max_length=10,
        description=(
            "With language 'multi': the languages the agent may reply in. The "
            "first one is used when the caller speaks something else."
        ),
    )
    dtmf_send_enabled: bool = Field(
        default=False,
        description=(
            "Expose the built-in send_dtmf tool so this agent can press keypad "
            "digits during a telephony call."
        ),
    )
    dtmf_receive_enabled: bool = Field(
        default=False,
        description=(
            "Capture caller keypad digits and deliver them to the agent as "
            "prefixed text such as 'DTMF: 1234#'."
        ),
    )
    dtmf_inter_digit_timeout_secs: float = Field(
        default=2.0,
        ge=0.3,
        le=10.0,
        description="Idle timeout in seconds before a received DTMF sequence is flushed.",
    )
    dtmf_termination_digit: str = Field(
        default="#",
        description="Key that immediately completes a received DTMF sequence. Empty disables it.",
    )
    dtmf_prefix: str = Field(
        default="DTMF: ",
        max_length=32,
        description="Prefix added to aggregated keypad input delivered to the agent.",
    )
    dtmf_digit_duration_ms: int = Field(
        default=250,
        ge=70,
        le=1000,
        description="Duration of each outbound DTMF tone in milliseconds.",
    )
    dtmf_inter_digit_gap_ms: int = Field(
        default=100,
        ge=50,
        le=2000,
        description="Silence between outbound DTMF tones in milliseconds.",
    )

    @field_validator("call_report_emails", mode="before")
    @classmethod
    def clean_call_report_emails(cls, value: object) -> object:
        """Trim, lower-case and de-duplicate; reject anything that is not an email."""
        if not isinstance(value, list):
            return value
        cleaned: list[str] = []
        for item in value:
            if not isinstance(item, str):
                raise ValueError("call report emails must be text")
            address = item.strip().lower()
            if not address:
                continue
            if len(address) > MAX_CALL_REPORT_EMAIL_LENGTH or not REPORT_EMAIL_PATTERN.match(
                address
            ):
                raise ValueError(f"'{item.strip()}' is not a valid email address")
            if address not in cleaned:
                cleaned.append(address)
        return cleaned

    @field_validator("dtmf_termination_digit")
    @classmethod
    def validate_dtmf_termination_digit(cls, value: str) -> str:
        stripped = value.strip() if isinstance(value, str) else value
        if stripped in {"", "#", "*"}:
            return stripped
        raise ValueError("dtmf_termination_digit must be '#', '*', or empty")

    @field_validator("dtmf_prefix")
    @classmethod
    def validate_dtmf_prefix(cls, value: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("dtmf_prefix must be a non-empty string")
        return value

    @field_validator("turn_start_strategy", mode="before")
    @classmethod
    def _coerce_retired_turn_start_strategy(cls, value: object) -> object:
        # "provisional_vad" was retired. The runtime already reads this key off
        # the raw dict and falls through to the default for anything it does not
        # recognise, so a row the data migration missed still runs correctly —
        # this keeps such a row loadable (and re-savable) through the API too.
        if value == "provisional_vad":
            return DEFAULT_TURN_START_STRATEGY
        return value

    @field_validator("call_dispositions")
    @classmethod
    def validate_call_dispositions(
        cls, value: list[CallDispositionOption]
    ) -> list[CallDispositionOption]:
        seen: set[str] = set()
        for option in value:
            normalized_code = option.code.casefold()
            if normalized_code in seen:
                raise ValueError("call disposition codes must be unique")
            seen.add(normalized_code)

        total_description_length = sum(len(option.description) for option in value)
        if total_description_length > MAX_CALL_DISPOSITION_DESCRIPTIONS_TOTAL_LENGTH:
            raise ValueError(
                "call disposition descriptions must total at most "
                f"{MAX_CALL_DISPOSITION_DESCRIPTIONS_TOTAL_LENGTH} characters"
            )
        return value

    @field_validator("external_pbx_lead_headers", mode="before")
    @classmethod
    def strip_lead_headers(cls, value: object) -> object:
        """Trim and de-duplicate while preserving the configured order."""
        if not isinstance(value, list):
            return value
        cleaned: list[str] = []
        for item in value:
            name = item.strip() if isinstance(item, str) else item
            if name and name not in cleaned:
                cleaned.append(name)
        return cleaned


class TextChatInactivityTimeoutConstraints(BaseModel):
    """Backend-owned timeout metadata consumed by generated API clients."""

    default_seconds: int = TEXT_CHAT_INACTIVITY_TIMEOUT_SECONDS
    minimum_seconds: int = MIN_TEXT_CHAT_INACTIVITY_TIMEOUT_SECONDS
    maximum_seconds: int = MAX_TEXT_CHAT_INACTIVITY_TIMEOUT_SECONDS


def get_default_workflow_configurations() -> WorkflowConfigurationDefaults:
    return WorkflowConfigurationDefaults()
