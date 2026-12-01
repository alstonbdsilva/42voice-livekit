"""Per-agent ElevenLabs voice, using the platform's own ElevenLabs key.

The key comes from the server environment and never leaves it: agents store only
which voice they picked. An agent without a selection is not affected at all.
"""

import time

import httpx
from loguru import logger

from api.constants import (
    ELEVENLABS_API_KEY,
    ELEVENLABS_BASE_URL,
    ELEVENLABS_TTS_MODEL,
)
from api.schemas.ai_model_configuration import EffectiveAIModelConfiguration
from api.schemas.workflow_configurations import AgentVoiceSelection
from api.services.configuration.registry import (
    ElevenlabsSTTConfiguration,
    ElevenlabsTTSConfiguration,
    ServiceProviders,
)

AGENT_VOICE_KEY = "agent_voice"
VOICE_LIST_CACHE_SECONDS = 300

_voice_cache: tuple[float, list[dict]] | None = None


class AgentVoiceError(Exception):
    """The voice list could not be loaded; the message is safe to show."""


def is_agent_voice_available() -> bool:
    return bool(ELEVENLABS_API_KEY)


def _read_selection(workflow_configurations: dict | None) -> AgentVoiceSelection | None:
    raw = (workflow_configurations or {}).get(AGENT_VOICE_KEY)
    if not raw:
        return None
    try:
        return AgentVoiceSelection.model_validate(raw)
    except ValueError as exc:
        logger.warning(f"[agent-voice] ignoring invalid saved voice: {exc}")
        return None


def apply_agent_voice(
    effective: EffectiveAIModelConfiguration,
    workflow_configurations: dict | None,
) -> EffectiveAIModelConfiguration:
    """Return the configuration this agent's calls should run with.

    With a voice selected, the agent speaks through ElevenLabs. A
    speech-to-speech setup cannot use an outside voice, so such an agent runs
    as ElevenLabs transcription -> the configured LLM -> ElevenLabs voice.
    """
    selection = _read_selection(workflow_configurations)
    if selection is None:
        return effective
    if not is_agent_voice_available():
        logger.warning(
            "[agent-voice] agent has a voice selected but ELEVENLABS_API_KEY is "
            "not set; using the default voice"
        )
        return effective
    if effective.llm is None:
        logger.warning("[agent-voice] no LLM configured; using the default setup")
        return effective

    current_tts = effective.tts
    model = (
        current_tts.model
        if current_tts is not None
        and current_tts.provider == ServiceProviders.ELEVENLABS.value
        else ELEVENLABS_TTS_MODEL
    )
    update: dict = {
        "tts": ElevenlabsTTSConfiguration(
            api_key=ELEVENLABS_API_KEY,
            voice=selection.voice_id,
            speed=selection.speed,
            model=model,
            base_url=ELEVENLABS_BASE_URL,
        )
    }
    # A cascade setup already has a transcriber; keep it.
    if effective.is_realtime or effective.stt is None:
        update["stt"] = ElevenlabsSTTConfiguration(
            api_key=ELEVENLABS_API_KEY,
            language="auto",
            base_url=ELEVENLABS_BASE_URL,
        )
        update["is_realtime"] = False
        update["realtime"] = None

    logger.info(
        f"[agent-voice] using ElevenLabs voice={selection.voice_id} model={model}"
    )
    return effective.model_copy(deep=True, update=update)


def _voice_summary(voice: dict) -> dict:
    labels = voice.get("labels") or {}
    return {
        "voice_id": voice["voice_id"],
        "name": voice.get("name") or voice["voice_id"],
        "gender": labels.get("gender"),
        "accent": labels.get("accent"),
        "language": labels.get("language"),
        "category": voice.get("category"),
        "preview_url": voice.get("preview_url"),
    }


async def list_agent_voices() -> list[dict]:
    """The voices in the platform's ElevenLabs account, cached briefly."""
    global _voice_cache

    if not is_agent_voice_available():
        return []
    if _voice_cache and time.monotonic() - _voice_cache[0] < VOICE_LIST_CACHE_SECONDS:
        return _voice_cache[1]

    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.get(
                f"{ELEVENLABS_BASE_URL.rstrip('/')}/v1/voices",
                headers={"xi-api-key": ELEVENLABS_API_KEY},
            )
    except httpx.HTTPError as exc:
        logger.warning(f"[agent-voice] could not reach ElevenLabs: {exc!r}")
        raise AgentVoiceError("Could not reach ElevenLabs. Try again.") from exc

    if response.status_code in (401, 403):
        logger.warning(f"[agent-voice] ElevenLabs refused the key: {response.status_code}")
        raise AgentVoiceError(
            "ElevenLabs refused the API key. Check the key and that it is allowed "
            "to read voices."
        )
    if response.status_code != 200:
        logger.warning(f"[agent-voice] ElevenLabs returned {response.status_code}")
        raise AgentVoiceError("ElevenLabs could not list the voices. Try again.")

    voices = [
        _voice_summary(voice)
        for voice in response.json().get("voices", [])
        if voice.get("voice_id")
    ]
    voices.sort(key=lambda voice: voice["name"].lower())
    _voice_cache = (time.monotonic(), voices)
    return voices
