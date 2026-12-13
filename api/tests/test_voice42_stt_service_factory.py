from types import SimpleNamespace
from unittest.mock import patch

import pytest
from pipecat.services.settings import NOT_GIVEN
from pipecat.transcriptions.language import Language

from api.services.configuration.registry import ServiceProviders
from api.services.pipecat.audio_config import AudioConfig
from api.services.pipecat.service_factory import (
    create_stt_service,
    voice42_stt_uses_flux_language,
    stt_uses_external_turns,
)


@pytest.fixture(autouse=True)
def _managed_services_url(monkeypatch):
    monkeypatch.setattr(
        "api.services.pipecat.service_factory.MPS_API_URL", "https://mps.test"
    )


def _audio_config() -> AudioConfig:
    return AudioConfig(
        transport_in_sample_rate=16000,
        transport_out_sample_rate=16000,
    )


def _voice42_config(language: str | None) -> SimpleNamespace:
    return SimpleNamespace(
        stt=SimpleNamespace(
            provider=ServiceProviders.VOICE42.value,
            api_key="mps-key",
            model="default",
            language=language,
        )
    )


@pytest.mark.parametrize(
    ("language", "uses_flux"),
    [
        (None, True),
        ("multi", True),
        ("es", True),
        ("en-GB", True),
        ("pt-BR", True),
        ("fr-CA", True),
        ("es-419", True),
        ("EN-gb", True),
        ("ar", False),
        ("ar-SA", False),
        ("zh-CN", False),
        ("ko-KR", False),
    ],
)
def test_voice42_flux_routing_and_turn_strategies_agree(language, uses_flux):
    assert voice42_stt_uses_flux_language(language) is uses_flux
    assert stt_uses_external_turns(_voice42_config(language)) is uses_flux


def test_create_voice42_multi_uses_flux_service_without_language_hint():
    user_config = _voice42_config("multi")

    with (
        patch(
            "api.services.pipecat.service_factory.Voice42FluxSTTService"
        ) as flux_service,
        patch("api.services.pipecat.service_factory.Voice42STTService") as stt_service,
    ):
        create_stt_service(user_config, _audio_config(), correlation_id="corr-123")

    flux_service.assert_called_once()
    stt_service.assert_not_called()
    kwargs = flux_service.call_args.kwargs
    assert kwargs["correlation_id"] == "corr-123"
    assert kwargs["settings"].model == "flux-general-multi"
    assert kwargs["settings"].language_hints is NOT_GIVEN


@pytest.mark.parametrize(
    ("language", "hint"),
    [("es", Language.ES), ("en-GB", Language.EN), ("pt-BR", Language.PT)],
)
def test_create_voice42_supported_language_uses_flux_service_with_hint(language, hint):
    user_config = _voice42_config(language)

    with (
        patch(
            "api.services.pipecat.service_factory.Voice42FluxSTTService"
        ) as flux_service,
        patch("api.services.pipecat.service_factory.Voice42STTService") as stt_service,
    ):
        create_stt_service(user_config, _audio_config(), keyterms=["Voice42"])

    flux_service.assert_called_once()
    stt_service.assert_not_called()
    kwargs = flux_service.call_args.kwargs
    assert kwargs["settings"].model == "flux-general-multi"
    assert kwargs["settings"].language_hints == [hint]
    assert kwargs["settings"].keyterm == ["Voice42"]


@pytest.mark.parametrize("language", ["ar", "ar-SA", "zh-CN", "ko-KR"])
def test_create_voice42_unsupported_language_falls_back_to_standard_stt_service(
    language,
):
    user_config = _voice42_config(language)

    with (
        patch(
            "api.services.pipecat.service_factory.Voice42FluxSTTService"
        ) as flux_service,
        patch("api.services.pipecat.service_factory.Voice42STTService") as stt_service,
    ):
        create_stt_service(
            user_config,
            _audio_config(),
            keyterms=["Voice42"],
            correlation_id="corr-123",
        )

    flux_service.assert_not_called()
    stt_service.assert_called_once()
    kwargs = stt_service.call_args.kwargs
    assert kwargs["correlation_id"] == "corr-123"
    assert kwargs["settings"].model == "default"
    assert kwargs["settings"].language == language
    assert kwargs["keyterms"] == ["Voice42"]
