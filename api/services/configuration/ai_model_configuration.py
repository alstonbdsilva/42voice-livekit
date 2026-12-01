from __future__ import annotations

import copy
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from loguru import logger
from pydantic import ValidationError

from api.constants import ENFORCE_GLOBAL_AI_MODELS, MPS_API_URL
from api.db import db_client
from api.db.platform_client import platform_client
from api.db.models import OrganizationConfigurationModel
from api.enums import OrganizationConfigurationKey
from api.schemas.ai_model_configuration import (
    VOICE42_DEFAULT_LANGUAGE,
    VOICE42_DEFAULT_VOICE,
    VOICE42_SPEED_MAX,
    VOICE42_SPEED_MIN,
    BYOKAIModelConfiguration,
    BYOKPipelineAIModelConfiguration,
    BYOKRealtimeAIModelConfiguration,
    Voice42ManagedAIModelConfiguration,
    EffectiveAIModelConfiguration,
    OrganizationAIModelConfigurationV2,
    compile_ai_model_configuration_v2,
)
from api.services.configuration.masking import (
    SERVICE_SECRET_FIELDS,
    contains_masked_key,
    mask_key,
    resolve_masked_api_keys,
)
from api.services.configuration.registry import ServiceProviders
from api.services.configuration.resolve import resolve_effective_config

AIModelConfigurationSource = Literal[
    "platform_org",
    "platform_global",
    "organization_v2",
    "legacy_user_v1",
    "empty",
]
WORKFLOW_MODEL_CONFIGURATION_V2_OVERRIDE_KEY = "model_configuration_v2_override"
WORKFLOW_PLATFORM_MODEL_CONFIGURATION_ID_KEY = "platform_model_configuration_id"

PLATFORM_MANAGED_SOURCES: frozenset[str] = frozenset(
    {"platform_org", "platform_global"}
)


@dataclass
class ResolvedAIModelConfiguration:
    effective: EffectiveAIModelConfiguration
    source: AIModelConfigurationSource
    organization_configuration: OrganizationAIModelConfigurationV2 | None = None

    @property
    def managed(self) -> bool:
        """True when the config comes from the super-admin platform layer."""
        return self.source in PLATFORM_MANAGED_SOURCES


@dataclass
class WorkflowAIModelConfigurationMigrationResult:
    workflow_count: int = 0
    definition_count: int = 0
    workflow_ids: list[int] | None = None


def _has_model_services(configuration: EffectiveAIModelConfiguration) -> bool:
    return any(
        service is not None
        for service in (
            configuration.llm,
            configuration.tts,
            configuration.stt,
            configuration.embeddings,
            configuration.realtime,
        )
    )


async def _get_superadmin_organization_id() -> int | None:
    """Find the organization ID of the platform superadmin."""
    try:
        from sqlalchemy import select
        from api.db.models import UserModel
        from api.enums import UserRole

        async with db_client.async_session() as session:
            stmt = (
                select(UserModel.selected_organization_id)
                .where(
                    (UserModel.is_superuser == True)  # noqa: E712
                    | (UserModel.role == UserRole.SUPERADMIN.value)
                )
                .order_by(UserModel.id.asc())
                .limit(1)
            )
            admin_org_id = (await session.execute(stmt)).scalar_one_or_none()
            if admin_org_id is not None:
                return admin_org_id
    except Exception as exc:
        logger.warning(f"[ai-config] could not determine superadmin organization: {exc}")
    return 1


async def get_resolved_ai_model_configuration(
    *,
    user_id: int | None = None,
    organization_id: int | None = None,
) -> ResolvedAIModelConfiguration:
    logger.info(
        f"[ai-config] resolving for user_id={user_id} organization_id={organization_id}"
    )

    # Global Enforcement Mode: All users/partners inherit the superadmin's AI model keys
    if ENFORCE_GLOBAL_AI_MODELS:
        logger.info(
            f"[ai-config] ENFORCE_GLOBAL_AI_MODELS is enabled; enforcing superadmin keys for org={organization_id}"
        )
        global_default = await platform_client.get_platform_config_value(
            OrganizationConfigurationKey.MODEL_CONFIGURATION_V2.value
        )
        if global_default:
            effective = _compile_v2_blob(global_default)
            if effective is not None:
                org_cfg = None
                try:
                    org_cfg = OrganizationAIModelConfigurationV2.model_validate(global_default)
                except Exception:
                    pass
                return ResolvedAIModelConfiguration(
                    effective=effective,
                    source="platform_global",
                    organization_configuration=org_cfg,
                )

        # Fallback to superadmin organization's configuration if not yet synced to platform_config
        admin_org_id = await _get_superadmin_organization_id()
        if admin_org_id is not None:
            admin_config = await get_organization_ai_model_configuration_v2(admin_org_id)
            if admin_config is not None:
                try:
                    await platform_client.upsert_platform_config(
                        OrganizationConfigurationKey.MODEL_CONFIGURATION_V2.value,
                        admin_config.model_dump(mode="json", exclude_none=True),
                    )
                except Exception as exc:
                    logger.warning(f"[ai-config] failed caching admin config to platform_config: {exc}")
                effective = compile_ai_model_configuration_v2(admin_config)
                return ResolvedAIModelConfiguration(
                    effective=effective,
                    source="platform_global",
                    organization_configuration=admin_config,
                )

        logger.warning("[ai-config] ENFORCE_GLOBAL_AI_MODELS is active but superadmin keys are not yet configured")
        return ResolvedAIModelConfiguration(
            effective=EffectiveAIModelConfiguration(),
            source="platform_global",
        )

    # Tier 1 — super-admin per-org override (managed; org users cannot edit/see keys)
    if organization_id is not None:
        org_override = await platform_client.get_org_model_configuration_v2(
            organization_id
        )
        logger.info(
            f"[ai-config] tier1 per-org override present={bool(org_override)} "
            f"(org_id={organization_id})"
        )
        effective = _compile_v2_blob(org_override)
        if effective is not None:
            logger.info(
                f"[ai-config] resolved source=platform_org "
                f"summary={_summarize_effective(effective)}"
            )
            return ResolvedAIModelConfiguration(
                effective=effective,
                source="platform_org",
            )

    # Tier 2 — super-admin global default (managed; applies to every org)
    global_default = await platform_client.get_platform_config_value(
        OrganizationConfigurationKey.MODEL_CONFIGURATION_V2.value
    )
    logger.info(
        f"[ai-config] tier2 global default present={bool(global_default)}"
    )
    effective = _compile_v2_blob(global_default)
    if effective is not None:
        logger.info(
            f"[ai-config] resolved source=platform_global "
            f"summary={_summarize_effective(effective)}"
        )
        return ResolvedAIModelConfiguration(
            effective=effective,
            source="platform_global",
        )

    # Tier 3 — org's own self-serve v2 config (OSS / BYOK)
    organization_configuration = await get_organization_ai_model_configuration_v2(
        organization_id
    )
    logger.info(
        f"[ai-config] tier3 org self-serve present={bool(organization_configuration)}"
    )
    if organization_configuration is not None:
        effective = compile_ai_model_configuration_v2(organization_configuration)
        logger.info(
            f"[ai-config] resolved source=organization_v2 "
            f"summary={_summarize_effective(effective)}"
        )
        return ResolvedAIModelConfiguration(
            effective=effective,
            source="organization_v2",
            organization_configuration=organization_configuration,
        )

    if user_id is None:
        logger.warning(
            "[ai-config] resolved source=empty (no platform config, no org config, "
            f"user_id is None) organization_id={organization_id}"
        )
        return ResolvedAIModelConfiguration(
            effective=EffectiveAIModelConfiguration(),
            source="empty",
        )

    legacy = await db_client.get_user_configurations(user_id)
    source = "legacy_user_v1" if _has_model_services(legacy) else "empty"
    log = logger.info if source == "legacy_user_v1" else logger.warning
    log(
        f"[ai-config] resolved source={source} (legacy user config) "
        f"user_id={user_id} summary={_summarize_effective(legacy)}"
    )
    return ResolvedAIModelConfiguration(
        effective=legacy,
        source=source,
    )


def _summarize_effective(effective: EffectiveAIModelConfiguration | None) -> dict:
    """Key-free summary of a resolved config for logging (never logs secrets)."""
    if effective is None:
        return {}
    summary: dict = {"is_realtime": effective.is_realtime}
    for section in ("llm", "stt", "tts", "realtime"):
        service = getattr(effective, section, None)
        if service is None:
            continue
        info = {"provider": getattr(service, "provider", None)}
        model = getattr(service, "model", None)
        if model is not None:
            info["model"] = model
        if section == "tts":
            info["voice"] = getattr(service, "voice", None)
        summary[section] = info
    return summary


def _compile_v2_blob(value: dict | None) -> EffectiveAIModelConfiguration | None:
    """Validate + compile a stored OrganizationAIModelConfigurationV2 blob."""
    if not value:
        return None
    try:
        configuration = OrganizationAIModelConfigurationV2.model_validate(value)
        return compile_ai_model_configuration_v2(configuration)
    except (ValidationError, ValueError) as exc:
        logger.warning(f"Invalid platform model configuration v2: {exc}. Skipping tier.")
        return None


async def _resolve_selected_platform_preset(
    preset_id,
) -> EffectiveAIModelConfiguration | None:
    """Resolve the admin preset chosen for an agent (or the default preset)."""
    preset = None
    if preset_id is not None:
        try:
            preset = await platform_client.get_model_configuration(int(preset_id))
        except (TypeError, ValueError):
            preset = None
        if preset is not None and not preset.is_active:
            logger.warning(
                f"[ai-config] selected preset id={preset_id} is inactive; "
                "falling back to default preset"
            )
            preset = None

    if preset is None:
        preset = await platform_client.get_default_model_configuration()

    if preset is None:
        active = await platform_client.list_active_model_configurations()
        if active:
            logger.info(
                f"[ai-config] no default preset; falling back to first active "
                f"preset id={active[0].id} name={active[0].name!r}"
            )
            preset = active[0]

    if preset is None:
        return None

    effective = _compile_v2_blob(preset.config)
    if effective is None:
        logger.warning(
            f"[ai-config] preset id={getattr(preset, 'id', None)} "
            f"name={getattr(preset, 'name', None)!r} has invalid config; skipping"
        )
        return None

    logger.info(
        f"[ai-config] resolved source=platform_preset id={preset.id} "
        f"name={preset.name!r} summary={_summarize_effective(effective)}"
    )
    return effective


async def get_effective_ai_model_configuration_for_workflow(
    *,
    user_id: int | None = None,
    organization_id: int | None = None,
    workflow_configurations: dict | None = None,
) -> EffectiveAIModelConfiguration:
    """The configuration an agent runs with, including its selected voice."""
    effective = await _resolve_workflow_model_configuration(
        user_id=user_id,
        organization_id=organization_id,
        workflow_configurations=workflow_configurations,
    )
    # Applied last so it also holds when global models are enforced.
    from api.services.agent_voice import apply_agent_voice

    return apply_agent_voice(effective, workflow_configurations)


async def _resolve_workflow_model_configuration(
    *,
    user_id: int | None,
    organization_id: int | None,
    workflow_configurations: dict | None,
) -> EffectiveAIModelConfiguration:
    # When global models are enforced, all workflows and runs use the superadmin configuration
    if ENFORCE_GLOBAL_AI_MODELS:
        resolved_config = await get_resolved_ai_model_configuration(
            user_id=user_id,
            organization_id=organization_id,
        )
        return resolved_config.effective

    workflow_configurations = workflow_configurations or {}
    v2_override = workflow_configurations.get(
        WORKFLOW_MODEL_CONFIGURATION_V2_OVERRIDE_KEY
    )
    preset_id = workflow_configurations.get(
        WORKFLOW_PLATFORM_MODEL_CONFIGURATION_ID_KEY
    )
    has_model_overrides = bool(workflow_configurations.get("model_overrides"))
    logger.info(
        f"[ai-config] workflow resolution user_id={user_id} "
        f"organization_id={organization_id} "
        f"platform_model_configuration_id={preset_id} "
        f"workflow_v2_override_present={bool(v2_override)} "
        f"model_overrides_present={has_model_overrides}"
    )

    # Primary managed path: an admin-defined preset selected for this agent.
    # Falls back to the default preset when the selection is missing/inactive.
    preset_effective = await _resolve_selected_platform_preset(preset_id)
    if preset_effective is not None:
        return preset_effective

    if v2_override:
        # NOTE: a per-workflow v2 override bypasses the platform-managed config entirely.
        effective = compile_ai_model_configuration_v2(
            OrganizationAIModelConfigurationV2.model_validate(v2_override)
        )
        logger.warning(
            "[ai-config] using per-workflow v2 override — platform/org config "
            f"bypassed. summary={_summarize_effective(effective)}"
        )
        return effective

    resolved_config = await get_resolved_ai_model_configuration(
        user_id=user_id,
        organization_id=organization_id,
    )
    effective = resolve_effective_config(
        resolved_config.effective,
        workflow_configurations.get("model_overrides"),
    )
    logger.info(
        f"[ai-config] workflow effective resolved (source={resolved_config.source}) "
        f"summary={_summarize_effective(effective)}"
    )
    return effective


async def get_organization_ai_model_configuration_v2(
    organization_id: int | None,
) -> OrganizationAIModelConfigurationV2 | None:
    row = await _get_organization_ai_model_configuration_v2_row(organization_id)
    return _parse_organization_ai_model_configuration_v2(row, organization_id)


async def update_organization_ai_model_configuration_last_validated_at(
    organization_id: int,
) -> None:
    await db_client.mark_configuration_validated(
        organization_id,
        OrganizationConfigurationKey.MODEL_CONFIGURATION_V2.value,
    )


async def _get_organization_ai_model_configuration_v2_row(
    organization_id: int | None,
) -> OrganizationConfigurationModel | None:
    if organization_id is None:
        return None
    return await db_client.get_configuration(
        organization_id,
        OrganizationConfigurationKey.MODEL_CONFIGURATION_V2.value,
    )


def _parse_organization_ai_model_configuration_v2(
    row: OrganizationConfigurationModel | None,
    organization_id: int | None,
) -> OrganizationAIModelConfigurationV2 | None:
    if row is None or not row.value:
        return None
    try:
        return OrganizationAIModelConfigurationV2.model_validate(row.value)
    except ValidationError as exc:
        logger.warning(
            "Invalid org AI model configuration v2 for organization "
            f"{organization_id}: {exc}. Falling back to legacy configuration."
        )
        return None


async def upsert_organization_ai_model_configuration_v2(
    organization_id: int,
    configuration: OrganizationAIModelConfigurationV2,
) -> OrganizationAIModelConfigurationV2:
    await db_client.upsert_configuration(
        organization_id,
        OrganizationConfigurationKey.MODEL_CONFIGURATION_V2.value,
        configuration.model_dump(mode="json", exclude_none=True),
        last_validated_at=datetime.now(UTC),
    )
    return configuration


async def migrate_workflow_model_configurations_to_v2(
    *,
    organization_id: int,
    fallback_user_config: EffectiveAIModelConfiguration,
) -> WorkflowAIModelConfigurationMigrationResult:
    workflows = await db_client.list_workflows_for_model_configuration_migration(
        organization_id
    )
    workflow_updates: list[tuple[int, dict]] = []
    definition_updates: list[tuple[int, dict]] = []
    migrated_workflow_ids: set[int] = set()

    for workflow in workflows:
        base_config = fallback_user_config

        workflow_configs, workflow_changed = (
            migrate_workflow_configuration_model_override_to_v2(
                workflow.workflow_configurations,
                base_config,
            )
        )
        if workflow_changed:
            workflow_updates.append((workflow.id, workflow_configs))
            migrated_workflow_ids.add(workflow.id)

        for definition in workflow.definitions:
            definition_configs, definition_changed = (
                migrate_workflow_configuration_model_override_to_v2(
                    definition.workflow_configurations,
                    base_config,
                )
            )
            if definition_changed:
                definition_updates.append((definition.id, definition_configs))
                migrated_workflow_ids.add(workflow.id)

    if workflow_updates or definition_updates:
        await db_client.bulk_update_workflow_model_configurations(
            organization_id=organization_id,
            workflow_updates=workflow_updates,
            definition_updates=definition_updates,
        )

    return WorkflowAIModelConfigurationMigrationResult(
        workflow_count=len(migrated_workflow_ids),
        definition_count=len(definition_updates),
        workflow_ids=sorted(migrated_workflow_ids),
    )


def migrate_workflow_configuration_model_override_to_v2(
    workflow_configurations: dict | None,
    base_config: EffectiveAIModelConfiguration,
) -> tuple[dict, bool]:
    if not isinstance(workflow_configurations, dict):
        return {}, False

    migrated = copy.deepcopy(workflow_configurations)
    model_overrides = migrated.get("model_overrides")
    existing_v2_override = migrated.get(WORKFLOW_MODEL_CONFIGURATION_V2_OVERRIDE_KEY)
    if not isinstance(model_overrides, dict):
        if "model_overrides" in migrated:
            migrated.pop("model_overrides", None)
            return migrated, True
        return migrated, False

    if not existing_v2_override:
        effective = resolve_effective_config(base_config, model_overrides)
        v2_override = convert_legacy_ai_model_configuration_to_v2(effective)
        migrated[WORKFLOW_MODEL_CONFIGURATION_V2_OVERRIDE_KEY] = v2_override.model_dump(
            mode="json", exclude_none=True
        )
    migrated.pop("model_overrides", None)
    return migrated, True


def merge_ai_model_configuration_v2_secrets(
    incoming: OrganizationAIModelConfigurationV2,
    existing: OrganizationAIModelConfigurationV2 | None,
) -> OrganizationAIModelConfigurationV2:
    if existing is None:
        return incoming

    incoming_dict = incoming.model_dump(mode="json", exclude_none=True)
    existing_dict = existing.model_dump(mode="json", exclude_none=True)

    if incoming_dict.get("mode") == "voice42" and existing_dict.get("mode") == "voice42":
        incoming_voice42 = incoming_dict.get("voice42") or {}
        existing_voice42 = existing_dict.get("voice42") or {}
        incoming_key = incoming_voice42.get("api_key")
        existing_key = existing_voice42.get("api_key")
        if incoming_key and existing_key and contains_masked_key(incoming_key):
            incoming_voice42["api_key"] = resolve_masked_api_keys(
                incoming_key,
                existing_key,
            )

    if incoming_dict.get("mode") == "byok" and existing_dict.get("mode") == "byok":
        _merge_byok_secret_fields(incoming_dict.get("byok"), existing_dict.get("byok"))

    return OrganizationAIModelConfigurationV2.model_validate(incoming_dict)


def check_for_masked_keys_in_ai_model_configuration_v2(
    configuration: OrganizationAIModelConfigurationV2,
) -> None:
    data = configuration.model_dump(mode="json", exclude_none=True)
    _raise_if_masked_secret(data)


def mask_ai_model_configuration_v2(
    configuration: OrganizationAIModelConfigurationV2 | None,
) -> dict | None:
    if configuration is None:
        return None
    data = configuration.model_dump(mode="json", exclude_none=True)
    _mask_secret_fields(data)
    return data


def convert_legacy_ai_model_configuration_to_v2(
    configuration: EffectiveAIModelConfiguration,
) -> OrganizationAIModelConfigurationV2:
    voice42_key = _first_voice42_api_key(configuration)
    if voice42_key:
        return _convert_any_voice42_legacy_configuration(configuration, voice42_key)

    if configuration.is_realtime:
        if configuration.realtime is None or configuration.llm is None:
            raise ValueError("Realtime legacy configuration is incomplete")
        return OrganizationAIModelConfigurationV2(
            mode="byok",
            byok=BYOKAIModelConfiguration(
                mode="realtime",
                realtime=BYOKRealtimeAIModelConfiguration(
                    realtime=configuration.realtime,
                    llm=configuration.llm,
                    embeddings=configuration.embeddings,
                ),
            ),
        )

    if (
        configuration.llm is None
        or configuration.tts is None
        or configuration.stt is None
    ):
        raise ValueError("Pipeline legacy configuration is incomplete")
    return OrganizationAIModelConfigurationV2(
        mode="byok",
        byok=BYOKAIModelConfiguration(
            mode="pipeline",
            pipeline=BYOKPipelineAIModelConfiguration(
                llm=configuration.llm,
                tts=configuration.tts,
                stt=configuration.stt,
                embeddings=configuration.embeddings,
            ),
        ),
    )


def voice42_embeddings_base_url() -> str:
    # AsyncOpenAI appends "/embeddings"; MPS exposes that under /api/v1/llm.
    return f"{MPS_API_URL}/api/v1/llm"


def apply_managed_embeddings_base_url(
    *,
    provider: str | None,
    base_url: str | None,
) -> str | None:
    if provider == ServiceProviders.VOICE42.value or provider == ServiceProviders.VOICE42:
        return voice42_embeddings_base_url()
    return base_url


def _merge_byok_secret_fields(incoming_byok: dict | None, existing_byok: dict | None):
    if not isinstance(incoming_byok, dict) or not isinstance(existing_byok, dict):
        return
    incoming_mode = incoming_byok.get("mode")
    existing_mode = existing_byok.get("mode")
    if incoming_mode != existing_mode:
        return
    section_names = (
        ("llm", "tts", "stt", "embeddings")
        if incoming_mode == "pipeline"
        else ("realtime", "llm", "embeddings")
    )
    incoming_container = incoming_byok.get(incoming_mode)
    existing_container = existing_byok.get(existing_mode)
    if not isinstance(incoming_container, dict) or not isinstance(
        existing_container, dict
    ):
        return
    for section_name in section_names:
        incoming_section = incoming_container.get(section_name)
        existing_section = existing_container.get(section_name)
        if isinstance(incoming_section, dict) and isinstance(existing_section, dict):
            _merge_service_secret_fields(incoming_section, existing_section)


def _merge_service_secret_fields(incoming: dict, existing: dict):
    if (
        incoming.get("provider") is not None
        and existing.get("provider") is not None
        and incoming.get("provider") != existing.get("provider")
    ):
        return
    for secret_field in SERVICE_SECRET_FIELDS:
        if secret_field not in existing:
            continue
        incoming_secret = incoming.get(secret_field)
        existing_secret = existing[secret_field]
        if incoming_secret is None:
            incoming[secret_field] = existing_secret
        elif contains_masked_key(incoming_secret):
            incoming[secret_field] = resolve_masked_api_keys(
                incoming_secret,
                existing_secret,
            )


def _raise_if_masked_secret(value):
    if isinstance(value, dict):
        for key, nested in value.items():
            if key in SERVICE_SECRET_FIELDS and contains_masked_key(nested):
                raise ValueError(
                    f"The {key} appears to be masked. Please provide the actual "
                    "value, not the masked value."
                )
            _raise_if_masked_secret(nested)
    elif isinstance(value, list):
        for item in value:
            _raise_if_masked_secret(item)


def _mask_secret_fields(value):
    if isinstance(value, dict):
        for key, nested in list(value.items()):
            if key in SERVICE_SECRET_FIELDS and nested:
                value[key] = _mask_secret_value(nested)
            else:
                _mask_secret_fields(nested)
    elif isinstance(value, list):
        for item in value:
            _mask_secret_fields(item)


def _mask_secret_value(value):
    if isinstance(value, list):
        return [mask_key(item) for item in value]
    return mask_key(value)


def _convert_any_voice42_legacy_configuration(
    configuration: EffectiveAIModelConfiguration,
    voice42_key: str,
) -> OrganizationAIModelConfigurationV2:
    speed = getattr(configuration.tts, "speed", 1.0)
    try:
        speed = float(speed)
    except (TypeError, ValueError):
        speed = 1.0
    if not VOICE42_SPEED_MIN <= speed <= VOICE42_SPEED_MAX:
        speed = 1.0
    return OrganizationAIModelConfigurationV2(
        mode="voice42",
        voice42=Voice42ManagedAIModelConfiguration(
            api_key=voice42_key,
            voice=getattr(configuration.tts, "voice", VOICE42_DEFAULT_VOICE)
            or VOICE42_DEFAULT_VOICE,
            speed=speed,
            language=getattr(configuration.stt, "language", VOICE42_DEFAULT_LANGUAGE)
            or VOICE42_DEFAULT_LANGUAGE,
        ),
    )


def _first_voice42_api_key(configuration: EffectiveAIModelConfiguration) -> str | None:
    for service in (
        configuration.llm,
        configuration.tts,
        configuration.stt,
        configuration.embeddings,
        configuration.realtime,
    ):
        if service is None or _provider(service) != ServiceProviders.VOICE42:
            continue
        try:
            return _single_api_key(service)
        except ValueError:
            continue
    return None


def _provider(service):
    return getattr(service, "provider", None)


def _single_api_key(service) -> str:
    if hasattr(service, "get_all_api_keys"):
        keys = service.get_all_api_keys()
        if len(keys) != 1:
            raise ValueError("Expected exactly one API key")
        return keys[0]
    key = getattr(service, "api_key", None)
    if not key:
        raise ValueError("Expected an API key")
    return key
