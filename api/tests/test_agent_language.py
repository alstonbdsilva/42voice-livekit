"""Per-agent language: default English, explicit codes, and multilingual."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from api.schemas.ai_model_configuration import EffectiveAIModelConfiguration
from api.schemas.workflow_configurations import WorkflowConfigurationDefaults
from api.services import agent_language
from api.services.agent_language import apply_agent_language, resolve_agent_language
from api.services.configuration.registry import (
    AzureSpeechSTTConfiguration,
    CartesiaTTSConfiguration,
    DeepgramSTTConfiguration,
    ElevenlabsSTTConfiguration,
    ElevenlabsTTSConfiguration,
    GoogleRealtimeLLMConfiguration,
    GoogleSTTConfiguration,
    OpenAILLMService,
    OpenAIRealtimeLLMConfiguration,
    SarvamSTTConfiguration,
    SarvamTTSConfiguration,
    SpeechmaticsSTTConfiguration,
    Voice42STTService,
)
from api.services.workflow.pipecat_engine_context_composer import (
    compose_system_prompt_for_node,
)


def cascade(stt=None, tts=None):
    return EffectiveAIModelConfiguration(
        llm=OpenAILLMService(api_key="k"),
        stt=stt or DeepgramSTTConfiguration(api_key="k"),
        tts=tts or ElevenlabsTTSConfiguration(api_key="k"),
    )


# --- resolver -------------------------------------------------------------


@pytest.mark.parametrize("configs", [None, {}, {"language": ""}, {"language": None}])
def test_unset_language_defaults_to_english(configs):
    plan = resolve_agent_language(configs)
    assert (plan.language, plan.source) == ("en", "default")


@pytest.mark.parametrize(
    "value, expected",
    [("hi-in", "hi-IN"), ("EN", "en"), ("Multi", "multi"), ("mr-IN", "mr-IN")],
)
def test_explicit_language_is_kept_and_normalized(value, expected):
    plan = resolve_agent_language({"language": value})
    assert (plan.language, plan.source) == (expected, "config")


def test_invalid_language_falls_back_to_default():
    assert resolve_agent_language({"language": "klingon!"}).language == "en"


def test_default_can_be_changed_by_env():
    with patch.object(agent_language, "DEFAULT_AGENT_LANGUAGE", "hi-IN"):
        assert resolve_agent_language({}).language == "hi-IN"


def test_supported_languages_only_apply_to_multi():
    multi = resolve_agent_language(
        {"language": "multi", "supported_languages": ["en", "hi-in", "bad!"]}
    )
    assert multi.supported_languages == ("en", "hi-IN")
    single = resolve_agent_language({"language": "en", "supported_languages": ["hi"]})
    assert single.supported_languages == ()


# --- provider codes -------------------------------------------------------


@pytest.mark.parametrize(
    "stt, expected",
    [
        (DeepgramSTTConfiguration(api_key="k"), "en"),
        (Voice42STTService(api_key="k"), "en"),
        (GoogleSTTConfiguration(api_key="k"), "en-US"),
        (AzureSpeechSTTConfiguration(api_key="k", region="r"), "en-US"),
        (SarvamSTTConfiguration(api_key="k"), "en-IN"),
        (ElevenlabsSTTConfiguration(api_key="k", language="auto"), "en"),
        (SpeechmaticsSTTConfiguration(api_key="k"), "en"),
    ],
)
def test_default_pins_every_transcriber_to_english(stt, expected):
    assert apply_agent_language(cascade(stt=stt), {}).stt.language == expected


@pytest.mark.parametrize(
    "tts, expected",
    [
        (ElevenlabsTTSConfiguration(api_key="k"), "en"),
        (CartesiaTTSConfiguration(api_key="k"), "en"),
        (SarvamTTSConfiguration(api_key="k"), "en-IN"),
    ],
)
def test_default_pins_the_voice_to_english(tts, expected):
    assert apply_agent_language(cascade(tts=tts), {}).tts.language == expected


def test_hindi_agent_gets_hindi_codes():
    result = apply_agent_language(
        cascade(stt=GoogleSTTConfiguration(api_key="k"), tts=SarvamTTSConfiguration(api_key="k")),
        {"language": "hi"},
    )
    assert (result.stt.language, result.tts.language) == ("hi-IN", "hi-IN")


def test_regional_english_is_kept_for_deepgram():
    result = apply_agent_language(cascade(), {"language": "en-IN"})
    assert result.stt.language == "en-IN"


def test_multi_uses_each_providers_detect_mode_and_leaves_voice_alone():
    multi = {"language": "multi"}
    deepgram = apply_agent_language(cascade(), multi)
    assert deepgram.stt.language == "multi"
    assert deepgram.tts.language is None
    eleven = apply_agent_language(cascade(stt=ElevenlabsSTTConfiguration(api_key="k")), multi)
    assert eleven.stt.language == "auto"
    sarvam = apply_agent_language(cascade(stt=SarvamSTTConfiguration(api_key="k")), multi)
    assert sarvam.stt.language == "unknown"


def test_multi_on_a_provider_that_cannot_detect_keeps_its_language():
    stt = SpeechmaticsSTTConfiguration(api_key="k", language="de")
    assert apply_agent_language(cascade(stt=stt), {"language": "multi"}).stt.language == "de"


def test_realtime_language():
    setup = EffectiveAIModelConfiguration(
        is_realtime=True, realtime=GoogleRealtimeLLMConfiguration(api_key="k", language="pt")
    )
    assert apply_agent_language(setup, {}).realtime.language == "en"
    openai = EffectiveAIModelConfiguration(
        is_realtime=True, realtime=OpenAIRealtimeLLMConfiguration(api_key="k", language="pt")
    )
    assert apply_agent_language(openai, {"language": "multi"}).realtime.language is None


# --- schema and prompt ----------------------------------------------------


@pytest.mark.parametrize("value", ["hindi", "en_US", "e"])
def test_schema_rejects_malformed_language(value):
    with pytest.raises(ValidationError):
        WorkflowConfigurationDefaults.model_validate({"language": value})


def test_schema_accepts_codes_and_multi():
    for value in ("en", "hi-IN", "multi"):
        WorkflowConfigurationDefaults.model_validate({"language": value})


def _prompt(configs) -> str:
    node = SimpleNamespace(prompt="Be helpful.", add_global_prompt=False)
    workflow = SimpleNamespace(
        global_node_id=None, language_rule=resolve_agent_language(configs).prompt_rule
    )
    return compose_system_prompt_for_node(
        node=node, workflow=workflow, format_prompt=lambda p: p, has_recordings=False
    )


def test_prompt_rule_follows_the_language():
    assert "in English only" in _prompt({})
    assert "in Hindi only" in _prompt({"language": "hi-IN"})
    multi = _prompt({"language": "multi", "supported_languages": ["en", "hi", "mr"]})
    assert "English, Hindi, Marathi" in multi
    assert "Otherwise reply in English" in multi
