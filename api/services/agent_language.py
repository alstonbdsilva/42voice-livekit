"""Per-agent language: the one place an agent's language is decided.

An agent sets ``workflow_configurations.language`` to one language (``"en"``,
``"en-IN"``, ``"hi-IN"`` ...) or to ``"multi"``, optionally with
``supported_languages``. Without it the agent uses ``DEFAULT_AGENT_LANGUAGE``
(English), never auto-detection: a transcriber left to detect the language can
pick the wrong one and the whole call follows it.

The resolved language is applied to the transcriber, the voice and
speech-to-speech models in each provider's own code format, and becomes a rule
in the system prompt.
"""

import re
from dataclasses import dataclass

from loguru import logger

from api.constants import DEFAULT_AGENT_LANGUAGE
from api.schemas.ai_model_configuration import EffectiveAIModelConfiguration
from api.services.configuration.registry import ServiceProviders

LANGUAGE_KEY = "language"
SUPPORTED_LANGUAGES_KEY = "supported_languages"
MULTI = "multi"

_CODE_PATTERN = re.compile(r"^([a-z]{2,3})(?:-([a-z]{2}))?$", re.IGNORECASE)

LANGUAGE_NAMES = {
    "en": "English",
    "hi": "Hindi",
    "mr": "Marathi",
    "bn": "Bengali",
    "gu": "Gujarati",
    "kn": "Kannada",
    "ml": "Malayalam",
    "ta": "Tamil",
    "te": "Telugu",
    "pa": "Punjabi",
    "ur": "Urdu",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
    "pt": "Portuguese",
    "it": "Italian",
    "nl": "Dutch",
    "ru": "Russian",
    "ja": "Japanese",
    "ar": "Arabic",
}

# Region used when a provider needs a locale and the agent gave a bare code.
_DEFAULT_REGIONS = {"en": "US", "es": "ES", "fr": "FR", "de": "DE", "pt": "BR"}
_INDIAN_LANGUAGES = {"hi", "mr", "bn", "gu", "kn", "ml", "ta", "te", "pa", "ur", "as", "or"}

P = ServiceProviders
# Providers that take a full locale ("en-US"); the rest take a bare code ("en").
_STT_LOCALE = {P.GOOGLE.value, P.AZURE_SPEECH.value}
_TTS_LOCALE = {P.GOOGLE.value, P.INWORLD.value, P.AZURE_SPEECH.value}
# Providers that accept either form; a region given by the agent is kept.
_STT_AS_GIVEN = {P.DEEPGRAM.value, P.VOICE42.value}
# Only Indian locales.
_INDIA_ONLY = {P.SARVAM.value}
# How each provider spells "detect the language".
_STT_MULTI = {
    P.DEEPGRAM.value: "multi",
    P.VOICE42.value: "multi",
    P.ELEVENLABS.value: "auto",
    P.SARVAM.value: "unknown",
}


@dataclass(frozen=True)
class LanguagePlan:
    """The language an agent runs in, and where that came from."""

    language: str  # "multi", "en" or a locale such as "en-IN"
    source: str  # "config" or "default"
    supported_languages: tuple[str, ...] = ()

    @property
    def is_multi(self) -> bool:
        return self.language == MULTI

    @property
    def base(self) -> str:
        return self.language.split("-", 1)[0]

    def locale(self) -> str:
        if "-" in self.language:
            return self.language
        if self.base in _INDIAN_LANGUAGES:
            return f"{self.base}-IN"
        region = _DEFAULT_REGIONS.get(self.base)
        return f"{self.base}-{region}" if region else self.language

    def stt_code(self, provider: str) -> str | None:
        """The transcriber's code, or None when the provider can't do it."""
        provider = _provider_key(provider)
        if self.is_multi:
            return _STT_MULTI.get(provider)
        if provider in _INDIA_ONLY:
            return f"{self.base}-IN"
        if provider in _STT_LOCALE:
            return self.locale()
        if provider in _STT_AS_GIVEN:
            return self.language
        return self.base

    def tts_code(self, provider: str) -> str | None:
        """The voice's code; None for multi (the voice follows the reply text)."""
        provider = _provider_key(provider)
        if self.is_multi:
            return None
        if provider in _INDIA_ONLY:
            return f"{self.base}-IN"
        if provider in _TTS_LOCALE:
            return self.locale()
        return self.base

    def realtime_code(self) -> str | None:
        return None if self.is_multi else self.base

    @property
    def prompt_rule(self) -> str:
        if not self.is_multi:
            name = language_name(self.language)
            return (
                "LANGUAGE RULE - MANDATORY:\n"
                f"Always speak and reply in {name} only, whatever language the "
                f"caller uses. If the caller speaks another language, reply in "
                f"simple {name} and, if needed, politely say that you can only "
                f"help in {name}. Never switch to another language or mix languages."
            )
        if self.supported_languages:
            names = ", ".join(language_name(c) for c in self.supported_languages)
            fallback = language_name(self.supported_languages[0])
            return (
                "LANGUAGE RULE - MANDATORY:\n"
                f"Reply in the language the caller speaks if it is one of: {names}. "
                f"Otherwise reply in {fallback}. Use one language per reply and "
                "switch only when the caller switches."
            )
        return (
            "LANGUAGE RULE - MANDATORY:\n"
            "Reply in the language the caller speaks. Use one language per reply "
            "and switch only when the caller switches."
        )


def _provider_key(provider) -> str:
    # ServiceProviders is a str Enum, but Enum hashes by member name, so turn
    # it into its plain value before any dict or set lookup.
    return getattr(provider, "value", provider)


def language_name(code: str) -> str:
    return LANGUAGE_NAMES.get(code.split("-", 1)[0].lower(), code)


def normalize_language(value: object) -> str | None:
    """Canonical form of a language value, or None if it isn't one."""
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    if value.lower() == MULTI:
        return MULTI
    match = _CODE_PATTERN.match(value)
    if not match:
        return None
    base, region = match.group(1).lower(), match.group(2)
    return f"{base}-{region.upper()}" if region else base


def resolve_agent_language(workflow_configurations: dict | None) -> LanguagePlan:
    configs = workflow_configurations or {}
    raw = configs.get(LANGUAGE_KEY)
    language = normalize_language(raw)
    source = "config"
    if language is None:
        if raw not in (None, ""):
            logger.warning(f"[agent-language] ignoring invalid language {raw!r}")
        language = normalize_language(DEFAULT_AGENT_LANGUAGE) or "en"
        source = "default"

    supported: tuple[str, ...] = ()
    if language == MULTI:
        listed = configs.get(SUPPORTED_LANGUAGES_KEY) or []
        if isinstance(listed, list):
            supported = tuple(
                code
                for code in (normalize_language(item) for item in listed)
                if code and code != MULTI
            )
    return LanguagePlan(language=language, source=source, supported_languages=supported)


def _with_language(service, code: str | None, *, keep_when_none: bool):
    if service is None or "language" not in type(service).model_fields:
        return None
    if code is None and keep_when_none:
        return None
    if getattr(service, "language", None) == code:
        return None
    return service.model_copy(update={"language": code})


def apply_agent_language(
    effective: EffectiveAIModelConfiguration,
    workflow_configurations: dict | None,
) -> EffectiveAIModelConfiguration:
    """Set the transcriber, voice and speech-to-speech language for this agent."""
    plan = resolve_agent_language(workflow_configurations)
    update: dict = {}

    stt = effective.stt
    if stt is not None:
        code = plan.stt_code(stt.provider)
        if code is None:
            logger.warning(
                f"[agent-language] {stt.provider} transcription cannot "
                f"auto-detect; keeping its configured language"
            )
        new_stt = _with_language(stt, code, keep_when_none=True)
        if new_stt is not None:
            update["stt"] = new_stt

    tts = effective.tts
    if tts is not None:
        new_tts = _with_language(tts, plan.tts_code(tts.provider), keep_when_none=True)
        if new_tts is not None:
            update["tts"] = new_tts

    realtime = effective.realtime
    if realtime is not None:
        new_realtime = _with_language(
            realtime, plan.realtime_code(), keep_when_none=False
        )
        if new_realtime is not None:
            update["realtime"] = new_realtime

    result = effective.model_copy(update=update) if update else effective
    logger.info(
        f"[agent-language] language={plan.language} source={plan.source} "
        f"stt_language={getattr(result.stt, 'language', None)} "
        f"tts_language={getattr(result.tts, 'language', None)} "
        f"realtime_language={getattr(result.realtime, 'language', None)}"
    )
    return result
