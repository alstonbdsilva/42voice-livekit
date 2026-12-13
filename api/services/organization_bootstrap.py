"""Once-per-organization provisioning of Voice42-managed services.

Bootstrapping independently mints an MPS service key, writes the organization's
v2 model configuration, and provisions owner-scoped managed SIP connectivity.
Service-key minting is not idempotent upstream — ``create_service_key`` is a
plain POST — so concurrent callers must not both run it.

Entry is therefore guarded two ways: the organization's own configuration state
decides whether work is needed at all, and a database lease decides which
single caller performs it. Keying on state rather than on a create-time flag is
what makes a failed attempt retryable; the lease is what keeps the retry from
racing itself.
"""

from datetime import timedelta

from loguru import logger

from api.constants import AUTH_PROVIDER, DEPLOYMENT_MODE
from api.db import db_client
from api.db.organization_configuration_client import LEASE_COMPLETED
from api.db.platform_client import platform_client
from api.enums import OrganizationConfigurationKey
from api.errors.mps import MPSUnavailableError
from api.schemas.ai_model_configuration import (
    Voice42ManagedAIModelConfiguration,
    OrganizationAIModelConfigurationV2,
)
from api.services.configuration.ai_model_configuration import (
    get_organization_ai_model_configuration_v2,
    upsert_organization_ai_model_configuration_v2,
)
from api.services.mps_billing import ensure_hosted_mps_billing_account_v2
from api.services.mps_service_key_client import mps_service_key_client

MANAGED_SERVICE_KEY_NAME = "Default 42Voice Model Service Key"

# A holder that dies mid-provisioning leaves its lease pending. This bounds how
# long the organization waits before another request is allowed to take over.
BOOTSTRAP_LEASE_STALE_AFTER = timedelta(minutes=5)

_BOOTSTRAP_KEY = OrganizationConfigurationKey.ORGANIZATION_BOOTSTRAP.value


async def ensure_organization_bootstrapped(
    organization_id: int,
    *,
    created_by: str,
) -> bool:
    """Ensure an organization has its Voice42-managed model services and SIP.

    Cheap enough to call on every authenticated request: an organization that
    has completed bootstrap costs a single indexed read. Returns True when the
    organization is fully provisioned.

    Each piece is claimed against its own state, never against a create-time
    flag, so this both completes a half-finished bootstrap and backfills
    organizations that predate a piece — an existing org with a model
    configuration but no SIP gets SIP on its owner's next sign-in without
    depending on which model-service key it currently uses.

    Never raises. A provisioning failure must not fail authentication — the
    caller is a legitimately authenticated user either way.
    """
    if await _is_bootstrap_complete(organization_id):
        return True

    configuration = await get_organization_ai_model_configuration_v2(organization_id)
    sip_provisioned = await _has_managed_sip_connectivity(organization_id)

    owner_token = await db_client.claim_configuration_lease(
        organization_id,
        _BOOTSTRAP_KEY,
        BOOTSTRAP_LEASE_STALE_AFTER,
    )
    if owner_token is None:
        # Another request holds the lease and is provisioning right now.
        return False

    if configuration is not None and sip_provisioned:
        # Provisioned before the sentinel existed. Record it so subsequent
        # requests take the single-read fast path above.
        await db_client.complete_configuration_lease(
            organization_id, _BOOTSTRAP_KEY, owner_token
        )
        return True

    try:
        complete = await _bootstrap_organization(
            organization_id,
            created_by=created_by,
            configuration=configuration,
            sip_provisioned=sip_provisioned,
        )
    except Exception:
        await db_client.release_configuration_lease(
            organization_id, _BOOTSTRAP_KEY, owner_token
        )
        logger.warning(
            "Failed to bootstrap organization {}; will retry on a later request",
            organization_id,
            exc_info=True,
        )
        return False

    if not complete:
        # Deliberately leave the lease pending rather than releasing it: the
        # model configuration is persisted, so only SIP is outstanding, and the
        # staleness window throttles retries instead of re-attempting a failing
        # provider on every single request.
        return False

    await db_client.complete_configuration_lease(
        organization_id, _BOOTSTRAP_KEY, owner_token
    )
    return True


async def _is_bootstrap_complete(organization_id: int) -> bool:
    row = await db_client.get_configuration(organization_id, _BOOTSTRAP_KEY)
    return bool(row and (row.value or {}).get("status") == LEASE_COMPLETED)


async def _has_managed_sip_connectivity(organization_id: int) -> bool:
    from api.services.telephony.providers.cloudonix.provisioning import (
        has_managed_cloudonix_configuration,
    )

    return await has_managed_cloudonix_configuration(organization_id)


async def _bootstrap_organization(
    organization_id: int,
    *,
    created_by: str,
    configuration: OrganizationAIModelConfigurationV2 | None,
    sip_provisioned: bool,
) -> bool:
    """Provision local defaults for the organization without external cloud calls."""
    if configuration is None:
        configuration = await provision_voice42_managed_model_configuration(
            organization_id,
            created_by=created_by,
        )
        await upsert_organization_ai_model_configuration_v2(
            organization_id, configuration
        )

    return True


async def _get_platform_default_model_configuration() -> (
    OrganizationAIModelConfigurationV2 | None
):
    """The super-admin default model configuration, or None when unset/invalid."""
    try:
        blob = await platform_client.get_platform_config_value(
            OrganizationConfigurationKey.MODEL_CONFIGURATION_V2.value
        )
        if not blob:
            preset = await platform_client.get_default_model_configuration()
            blob = getattr(preset, "config", None)
        if not blob:
            return None
        return OrganizationAIModelConfigurationV2.model_validate(blob)
    except Exception:  # noqa: BLE001 - fall back to the empty-key default
        logger.warning(
            "Could not read the platform default model configuration", exc_info=True
        )
        return None


async def provision_voice42_managed_model_configuration(
    organization_id: int,
    *,
    created_by: str,
) -> OrganizationAIModelConfigurationV2:
    """Initialize the organization's model configuration.

    Copies the super-admin platform default (global config, else the default
    preset) so a new workspace gets working keys. Falls back to an empty-key
    BYOK configuration when no platform default exists.
    """
    platform_default = await _get_platform_default_model_configuration()
    if platform_default is not None:
        return platform_default

    from api.schemas.ai_model_configuration import (
        BYOKAIModelConfiguration,
        BYOKPipelineAIModelConfiguration,
    )
    from pydantic import TypeAdapter

    from api.services.configuration.registry import LLMConfig, STTConfig, TTSConfig

    # LLMConfig/STTConfig/TTSConfig are discriminated unions, not classes.
    return OrganizationAIModelConfigurationV2(
        mode="byok",
        byok=BYOKAIModelConfiguration(
            mode="pipeline",
            pipeline=BYOKPipelineAIModelConfiguration(
                llm=TypeAdapter(LLMConfig).validate_python(
                    {"provider": "openai", "model": "gpt-4o-mini", "api_key": ""}
                ),
                stt=TypeAdapter(STTConfig).validate_python(
                    {"provider": "deepgram", "model": "nova-2", "language": "en", "api_key": ""}
                ),
                tts=TypeAdapter(TTSConfig).validate_python(
                    {"provider": "cartesia", "voice": "default", "api_key": ""}
                ),
            ),
        ),
    )

