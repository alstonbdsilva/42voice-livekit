"""Per-agent ElevenLabs voice (Agent settings > Voice Configuration)."""

from unittest.mock import AsyncMock, patch

import httpx
import pytest
from pydantic import ValidationError

from api.schemas.ai_model_configuration import EffectiveAIModelConfiguration
from api.schemas.workflow_configurations import WorkflowConfigurationDefaults
from api.services import agent_voice
from api.services.configuration import ai_model_configuration
from api.services.configuration.registry import (
    DeepgramSTTConfiguration,
    ElevenlabsTTSConfiguration,
    OpenAILLMService,
    OpenAIRealtimeLLMConfiguration,
)

SELECTION = {"agent_voice": {"voice_id": "voice123", "speed": 1.1}}


@pytest.fixture(autouse=True)
def platform_key():
    agent_voice._voice_cache = None
    with patch.object(agent_voice, "ELEVENLABS_API_KEY", "platform-key"):
        yield
    agent_voice._voice_cache = None


def realtime_setup():
    return EffectiveAIModelConfiguration(
        is_realtime=True,
        realtime=OpenAIRealtimeLLMConfiguration(api_key="openai-key"),
        llm=OpenAILLMService(api_key="openai-key"),
    )


def cascade_setup():
    return EffectiveAIModelConfiguration(
        llm=OpenAILLMService(api_key="openai-key"),
        stt=DeepgramSTTConfiguration(api_key="deepgram-key"),
        tts=ElevenlabsTTSConfiguration(
            api_key="admin-key", model="eleven_turbo_v2_5"
        ),
    )


def test_an_agent_without_a_voice_is_not_touched():
    setup = realtime_setup()
    assert agent_voice.apply_agent_voice(setup, {}) is setup
    assert agent_voice.apply_agent_voice(setup, None) is setup
    assert agent_voice.apply_agent_voice(setup, {"agent_voice": None}) is setup


def test_a_voice_turns_speech_to_speech_into_elevenlabs_in_and_out():
    setup = realtime_setup()
    result = agent_voice.apply_agent_voice(setup, SELECTION)

    assert result.is_realtime is False
    assert result.realtime is None
    assert result.tts.provider == "elevenlabs"
    assert result.tts.voice == "voice123"
    assert result.tts.speed == 1.1
    assert result.tts.model == "eleven_flash_v2_5"
    assert result.stt.provider == "elevenlabs"
    assert result.llm.model == setup.llm.model
    # The shared configuration other agents use is unchanged.
    assert setup.is_realtime is True
    assert setup.tts is None


def test_a_cascade_setup_keeps_its_transcriber_and_voice_model():
    result = agent_voice.apply_agent_voice(cascade_setup(), SELECTION)

    assert result.stt.provider == "deepgram"
    assert result.tts.voice == "voice123"
    assert result.tts.model == "eleven_turbo_v2_5"
    assert result.tts.api_key == "platform-key"


def test_without_a_server_key_the_default_voice_is_used():
    setup = realtime_setup()
    with patch.object(agent_voice, "ELEVENLABS_API_KEY", ""):
        assert agent_voice.apply_agent_voice(setup, SELECTION) is setup


def test_a_broken_saved_value_never_stops_a_call():
    setup = realtime_setup()
    broken = {"agent_voice": {"voice_id": "../../etc"}}
    assert agent_voice.apply_agent_voice(setup, broken) is setup


async def test_the_voice_applies_even_when_global_models_are_enforced():
    with (
        patch.object(ai_model_configuration, "ENFORCE_GLOBAL_AI_MODELS", True),
        patch.object(
            ai_model_configuration,
            "get_resolved_ai_model_configuration",
            AsyncMock(
                return_value=ai_model_configuration.ResolvedAIModelConfiguration(
                    effective=realtime_setup(), source="platform_global"
                )
            ),
        ),
    ):
        resolve = ai_model_configuration.get_effective_ai_model_configuration_for_workflow
        chosen = await resolve(organization_id=2, workflow_configurations=SELECTION)
        other = await resolve(organization_id=2, workflow_configurations={})

    assert chosen.tts.voice == "voice123"
    assert chosen.is_realtime is False
    assert other.is_realtime is True


def test_saving_validates_the_selection():
    saved = WorkflowConfigurationDefaults(**SELECTION).model_dump(exclude_unset=True)
    assert saved == SELECTION
    assert WorkflowConfigurationDefaults().agent_voice is None
    for bad in ({"voice_id": ""}, {"voice_id": "ok", "speed": 2.0}):
        with pytest.raises(ValidationError):
            WorkflowConfigurationDefaults(agent_voice=bad)


def fake_elevenlabs(status=200, voices=None):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(status, json={"voices": voices or []})

    real_client = httpx.AsyncClient

    def client(**kwargs):
        return real_client(transport=httpx.MockTransport(handler), **kwargs)

    return calls, patch.object(agent_voice.httpx, "AsyncClient", client)


async def test_voices_are_listed_without_leaking_the_key_and_cached():
    calls, patched = fake_elevenlabs(
        voices=[
            {"voice_id": "b", "name": "Zed"},
            {
                "voice_id": "a",
                "name": "Anika",
                "labels": {"gender": "female"},
                "preview_url": "https://example.com/a.mp3",
            },
        ]
    )
    with patched:
        first = await agent_voice.list_agent_voices()
        second = await agent_voice.list_agent_voices()

    assert [v["name"] for v in first] == ["Anika", "Zed"]
    assert first[0]["gender"] == "female"
    assert second == first
    assert len(calls) == 1
    assert calls[0].headers["xi-api-key"] == "platform-key"
    assert "platform-key" not in str(first)


async def test_a_refused_key_gives_a_readable_error():
    _, patched = fake_elevenlabs(status=401)
    with patched, pytest.raises(agent_voice.AgentVoiceError, match="refused"):
        await agent_voice.list_agent_voices()


async def test_no_key_lists_nothing():
    with patch.object(agent_voice, "ELEVENLABS_API_KEY", ""):
        assert await agent_voice.list_agent_voices() == []
