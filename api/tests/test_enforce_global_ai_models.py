import pytest
from unittest.mock import AsyncMock, MagicMock
from fastapi import HTTPException

from api.enums import UserRole
from api.schemas.ai_model_configuration import (
    EffectiveAIModelConfiguration,
    OrganizationAIModelConfigurationV2,
    Voice42ManagedAIModelConfiguration,
)
from api.services.configuration.ai_model_configuration import (
    get_resolved_ai_model_configuration,
    get_effective_ai_model_configuration_for_workflow,
)
from api.routes.organization import save_model_configuration_v2


def _make_sample_config() -> OrganizationAIModelConfigurationV2:
    return OrganizationAIModelConfigurationV2(
        mode="voice42",
        voice42=Voice42ManagedAIModelConfiguration(
            api_key="admin-mps-key",
            voice="default",
            speed=1.0,
            language="multi",
        ),
    )


@pytest.mark.asyncio
async def test_enforce_global_ai_models_inherits_admin_keys_for_all_orgs(monkeypatch):
    """When ENFORCE_GLOBAL_AI_MODELS is True, any organization resolves to the platform admin configuration."""
    admin_config = _make_sample_config()
    raw_admin_dict = admin_config.model_dump(mode="json", exclude_none=True)

    monkeypatch.setattr(
        "api.services.configuration.ai_model_configuration.ENFORCE_GLOBAL_AI_MODELS",
        True,
    )
    monkeypatch.setattr(
        "api.services.configuration.ai_model_configuration.platform_client.get_platform_config_value",
        AsyncMock(return_value=raw_admin_dict),
    )

    # Resolve for a partner/customer organization (e.g. org_id=999)
    resolved = await get_resolved_ai_model_configuration(organization_id=999)

    assert resolved.source == "platform_global"
    assert resolved.effective.llm is not None
    assert resolved.effective.llm.provider == "voice42"
    assert resolved.effective.tts.provider == "voice42"
    assert resolved.effective.stt.provider == "voice42"


@pytest.mark.asyncio
async def test_enforce_global_ai_models_workflow_resolution_forces_admin_keys(monkeypatch):
    """When ENFORCE_GLOBAL_AI_MODELS is True, workflow execution always uses admin global keys."""
    admin_config = _make_sample_config()
    raw_admin_dict = admin_config.model_dump(mode="json", exclude_none=True)

    monkeypatch.setattr(
        "api.services.configuration.ai_model_configuration.ENFORCE_GLOBAL_AI_MODELS",
        True,
    )
    monkeypatch.setattr(
        "api.services.configuration.ai_model_configuration.platform_client.get_platform_config_value",
        AsyncMock(return_value=raw_admin_dict),
    )

    # Even if workflow configurations has custom overrides, global enforcement overrides it
    workflow_effective = await get_effective_ai_model_configuration_for_workflow(
        organization_id=999,
        workflow_configurations={
            "model_overrides": {"llm": {"api_key": "user-custom-key"}},
        },
    )

    assert workflow_effective.llm.provider == "voice42"


@pytest.mark.asyncio
async def test_enforce_global_ai_models_fallback_to_admin_org_and_caches(monkeypatch):
    """If platform_config is not yet populated, fallback to superadmin's org configuration and cache it."""
    admin_config = _make_sample_config()

    monkeypatch.setattr(
        "api.services.configuration.ai_model_configuration.ENFORCE_GLOBAL_AI_MODELS",
        True,
    )
    # 1st call returns None from platform_config
    monkeypatch.setattr(
        "api.services.configuration.ai_model_configuration.platform_client.get_platform_config_value",
        AsyncMock(return_value=None),
    )
    upsert_mock = AsyncMock()
    monkeypatch.setattr(
        "api.services.configuration.ai_model_configuration.platform_client.upsert_platform_config",
        upsert_mock,
    )
    monkeypatch.setattr(
        "api.services.configuration.ai_model_configuration._get_superadmin_organization_id",
        AsyncMock(return_value=1),
    )
    monkeypatch.setattr(
        "api.services.configuration.ai_model_configuration.get_organization_ai_model_configuration_v2",
        AsyncMock(return_value=admin_config),
    )

    resolved = await get_resolved_ai_model_configuration(organization_id=456)

    assert resolved.source == "platform_global"
    assert resolved.effective.llm.provider == "voice42"
    assert upsert_mock.called


@pytest.mark.asyncio
async def test_non_admin_cannot_save_when_global_models_enforced(monkeypatch):
    """Non-superadmins receive 403 Forbidden when attempting to update AI models with flag enabled."""
    monkeypatch.setattr("api.routes.organization.ENFORCE_GLOBAL_AI_MODELS", True)

    normal_user = MagicMock()
    normal_user.is_superuser = False
    normal_user.role = UserRole.NORMAL_USER.value
    normal_user.selected_organization_id = 42

    with pytest.raises(HTTPException) as exc_info:
        await save_model_configuration_v2(
            request=_make_sample_config(),
            user=normal_user,
        )

    assert exc_info.value.status_code == 403
    assert "centrally managed by the platform administrator" in str(exc_info.value.detail)


@pytest.mark.asyncio
async def test_superadmin_can_save_and_syncs_to_platform_config(monkeypatch):
    """Superadmin successfully saves and updates platform_client.upsert_platform_config."""
    monkeypatch.setattr("api.routes.organization.ENFORCE_GLOBAL_AI_MODELS", True)

    super_user = MagicMock()
    super_user.is_superuser = True
    super_user.role = UserRole.SUPERADMIN.value
    super_user.selected_organization_id = 1
    super_user.provider_id = "admin-provider-1"

    monkeypatch.setattr(
        "api.routes.organization.get_organization_ai_model_configuration_v2",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(
        "api.routes.organization.upsert_organization_ai_model_configuration_v2",
        AsyncMock(),
    )
    platform_upsert_mock = AsyncMock()
    monkeypatch.setattr(
        "api.routes.organization.platform_client.upsert_platform_config",
        platform_upsert_mock,
    )
    monkeypatch.setattr(
        "api.routes.organization.UserConfigurationValidator.validate",
        AsyncMock(),
    )

    admin_config = _make_sample_config()
    monkeypatch.setattr(
        "api.routes.organization.get_resolved_ai_model_configuration",
        AsyncMock(return_value=MagicMock(
            source="platform_global",
            organization_configuration=admin_config,
            effective=EffectiveAIModelConfiguration(),
        )),
    )

    response = await save_model_configuration_v2(
        request=admin_config,
        user=super_user,
    )

    assert platform_upsert_mock.called
    assert response.enforce_global_ai_models is True


@pytest.mark.asyncio
async def test_when_flag_false_standard_byok_behavior_maintained(monkeypatch):
    """When ENFORCE_GLOBAL_AI_MODELS is False, each organization uses its own self-serve configuration."""
    monkeypatch.setattr(
        "api.services.configuration.ai_model_configuration.ENFORCE_GLOBAL_AI_MODELS",
        False,
    )
    monkeypatch.setattr(
        "api.services.configuration.ai_model_configuration.platform_client.get_org_model_configuration_v2",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(
        "api.services.configuration.ai_model_configuration.platform_client.get_platform_config_value",
        AsyncMock(return_value=None),
    )

    org_config = _make_sample_config()
    monkeypatch.setattr(
        "api.services.configuration.ai_model_configuration.get_organization_ai_model_configuration_v2",
        AsyncMock(return_value=org_config),
    )

    resolved = await get_resolved_ai_model_configuration(organization_id=77)

    assert resolved.source == "organization_v2"
    assert resolved.effective.llm.provider == "voice42"

