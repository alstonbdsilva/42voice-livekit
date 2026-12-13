from types import SimpleNamespace
from unittest.mock import patch

from api.services.configuration.registry import ServiceProviders
from api.services.pipecat.service_factory import create_llm_service


def test_create_voice42_llm_service_passes_variable_extraction_usage_context():
    user_config = SimpleNamespace(
        llm=SimpleNamespace(
            provider=ServiceProviders.VOICE42.value,
            api_key="mps-key",
            model="default",
        )
    )

    with patch(
        "api.services.pipecat.service_factory.MPS_API_URL", "https://mps.test"
    ), patch(
        "api.services.pipecat.service_factory.Voice42LLMService"
    ) as voice42_llm_service:
        create_llm_service(
            user_config,
            correlation_id="corr-123",
            usage_context="variable_extraction",
        )

    kwargs = voice42_llm_service.call_args.kwargs
    assert kwargs["correlation_id"] == "corr-123"
    assert kwargs["usage_context"] == "variable_extraction"
