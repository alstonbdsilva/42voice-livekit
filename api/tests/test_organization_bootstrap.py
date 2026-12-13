from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from api.db.organization_configuration_client import LEASE_COMPLETED, LEASE_PENDING
from api.schemas.ai_model_configuration import (
    Voice42ManagedAIModelConfiguration,
    OrganizationAIModelConfigurationV2,
)
from api.services import organization_bootstrap as bootstrap

ORG_ID = 42
CREATED_BY = "provider-user"
EXISTING_KEY = "existing-svc-key"
MINTED_KEY = "minted-svc-key"
LEASE_OWNER_TOKEN = "lease-owner-token"


def _voice42_config(api_key: str) -> OrganizationAIModelConfigurationV2:
    return OrganizationAIModelConfigurationV2(
        mode="voice42",
        voice42=Voice42ManagedAIModelConfiguration(api_key=api_key),
    )


def _byok_config() -> OrganizationAIModelConfigurationV2:
    """A BYOK org: real ones carry provider blocks, but only `voice42` matters here."""
    return OrganizationAIModelConfigurationV2.model_construct(mode="byok", voice42=None)


@pytest.fixture(autouse=True)
def sentinel(monkeypatch):
    """Bootstrap sentinel row; absent by default. Autouse so no test hits the DB."""
    state = SimpleNamespace(row=None)
    monkeypatch.setattr(
        bootstrap.db_client,
        "get_configuration",
        AsyncMock(side_effect=lambda *_: state.row),
    )
    return state


@pytest.fixture(autouse=True)
def sip_present(monkeypatch):
    """Whether managed SIP already exists; False by default."""
    mock = AsyncMock(return_value=False)
    monkeypatch.setattr(bootstrap, "_has_managed_sip_connectivity", mock)
    return mock


@pytest.fixture(autouse=True)
def sip(monkeypatch):
    """Provisioning of managed SIP. Autouse so no test reaches a real provider."""
    mock = AsyncMock(return_value=True)
    monkeypatch.setattr(
        bootstrap, "provision_managed_sip_connectivity", mock, raising=False
    )
    return mock


@pytest.fixture(autouse=True)
def platform_default(monkeypatch):
    """Platform default model configuration; absent by default."""
    state = SimpleNamespace(
        global_blob=None,
        preset=None,
    )
    monkeypatch.setattr(
        bootstrap.platform_client,
        "get_platform_config_value",
        AsyncMock(side_effect=lambda *_: state.global_blob),
    )
    monkeypatch.setattr(
        bootstrap.platform_client,
        "get_default_model_configuration",
        AsyncMock(side_effect=lambda: state.preset),
    )
    return state


def _byok_blob(api_key: str) -> dict:
    return {
        "mode": "byok",
        "byok": {
            "mode": "pipeline",
            "pipeline": {
                "llm": {"provider": "openai", "model": "gpt-4o-mini", "api_key": api_key},
                "stt": {"provider": "deepgram", "model": "nova-2", "language": "en", "api_key": api_key},
                "tts": {"provider": "cartesia", "voice": "default", "api_key": api_key},
            },
        },
    }


@pytest.mark.asyncio
async def test_new_org_copies_the_platform_global_default(platform_default):
    platform_default.global_blob = _byok_blob("platform-key")

    configuration = await bootstrap.provision_voice42_managed_model_configuration(
        ORG_ID, created_by=CREATED_BY
    )

    assert configuration.byok.pipeline.llm.api_key == "platform-key"
    assert configuration.byok.pipeline.stt.api_key == "platform-key"
    assert configuration.byok.pipeline.tts.api_key == "platform-key"


@pytest.mark.asyncio
async def test_new_org_falls_back_to_the_default_preset(platform_default):
    platform_default.preset = SimpleNamespace(config=_byok_blob("preset-key"))

    configuration = await bootstrap.provision_voice42_managed_model_configuration(
        ORG_ID, created_by=CREATED_BY
    )

    assert configuration.byok.pipeline.llm.api_key == "preset-key"


@pytest.mark.asyncio
async def test_new_org_without_platform_default_keeps_empty_key_fallback():
    configuration = await bootstrap.provision_voice42_managed_model_configuration(
        ORG_ID, created_by=CREATED_BY
    )

    assert configuration.byok.pipeline.llm.api_key == ""


@pytest.mark.asyncio
async def test_invalid_platform_default_keeps_empty_key_fallback(platform_default):
    platform_default.global_blob = {"mode": "nonsense"}

    configuration = await bootstrap.provision_voice42_managed_model_configuration(
        ORG_ID, created_by=CREATED_BY
    )

    assert configuration.byok.pipeline.llm.api_key == ""


@pytest.fixture
def config(monkeypatch):
    """The org's existing v2 model configuration; absent by default."""
    mock = AsyncMock(return_value=None)
    monkeypatch.setattr(bootstrap, "get_organization_ai_model_configuration_v2", mock)
    return mock


@pytest.fixture
def lease(monkeypatch):
    calls = SimpleNamespace(
        claim=AsyncMock(return_value=LEASE_OWNER_TOKEN),
        complete=AsyncMock(),
        release=AsyncMock(),
    )
    monkeypatch.setattr(bootstrap.db_client, "claim_configuration_lease", calls.claim)
    monkeypatch.setattr(
        bootstrap.db_client, "complete_configuration_lease", calls.complete
    )
    monkeypatch.setattr(
        bootstrap.db_client, "release_configuration_lease", calls.release
    )
    return calls


@pytest.fixture
def mps(monkeypatch):
    create_service_key = AsyncMock(return_value={"service_key": MINTED_KEY})
    monkeypatch.setattr(
        bootstrap.mps_service_key_client, "create_service_key", create_service_key
    )
    monkeypatch.setattr(bootstrap, "ensure_hosted_mps_billing_account_v2", AsyncMock())
    return create_service_key


@pytest.fixture
def upsert(monkeypatch):
    mock = AsyncMock()
    monkeypatch.setattr(
        bootstrap, "upsert_organization_ai_model_configuration_v2", mock
    )
    return mock


@pytest.mark.asyncio
async def test_completed_sentinel_short_circuits(
    sentinel, config, lease, mps, upsert, sip
):
    """The settled case must cost one read and touch nothing else."""
    sentinel.row = SimpleNamespace(value={"status": LEASE_COMPLETED})

    assert await bootstrap.ensure_organization_bootstrapped(
        ORG_ID, created_by=CREATED_BY
    )

    config.assert_not_awaited()
    lease.claim.assert_not_awaited()
    mps.assert_not_awaited()
    sip.assert_not_awaited()


@pytest.mark.asyncio
async def test_pending_sentinel_does_not_short_circuit(
    sentinel, config, lease, mps, upsert, sip, sip_present
):
    """Only a terminal sentinel means done; a pending one is work in progress."""
    sentinel.row = SimpleNamespace(value={"status": LEASE_PENDING})
    config.return_value = _voice42_config(EXISTING_KEY)

    await bootstrap.ensure_organization_bootstrapped(ORG_ID, created_by=CREATED_BY)

    lease.claim.assert_awaited_once()


@pytest.mark.asyncio
async def test_fully_provisioned_org_backfills_the_sentinel(
    config, lease, mps, upsert, sip, sip_present
):
    """Orgs provisioned before the sentinel existed must reach the fast path."""
    config.return_value = _voice42_config(EXISTING_KEY)
    sip_present.return_value = True

    assert await bootstrap.ensure_organization_bootstrapped(
        ORG_ID, created_by=CREATED_BY
    )

    lease.claim.assert_awaited_once()
    mps.assert_not_awaited()
    sip.assert_not_awaited()
    lease.complete.assert_awaited_once_with(
        ORG_ID, bootstrap._BOOTSTRAP_KEY, LEASE_OWNER_TOKEN
    )


@pytest.mark.asyncio
async def test_losing_the_lease_skips_provisioning(config, lease, mps, upsert, sip):
    """A concurrent request already holds it; minting again would duplicate keys."""
    lease.claim.return_value = None

    assert not await bootstrap.ensure_organization_bootstrapped(
        ORG_ID, created_by=CREATED_BY
    )

    mps.assert_not_awaited()
    upsert.assert_not_awaited()
    sip.assert_not_awaited()
    lease.complete.assert_not_awaited()
    lease.release.assert_not_awaited()


@pytest.mark.asyncio
async def test_billing_failure_does_not_discard_the_model_configuration(
    monkeypatch, config, lease, mps, upsert, sip
):
    monkeypatch.setattr(
        bootstrap,
        "ensure_hosted_mps_billing_account_v2",
        AsyncMock(side_effect=RuntimeError("billing down")),
    )

    assert await bootstrap.ensure_organization_bootstrapped(
        ORG_ID, created_by=CREATED_BY
    )

    upsert.assert_awaited_once()
    lease.complete.assert_awaited_once_with(
        ORG_ID, bootstrap._BOOTSTRAP_KEY, LEASE_OWNER_TOKEN
    )
