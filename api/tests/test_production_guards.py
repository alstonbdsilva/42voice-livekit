"""Startup guards: default JWT secret refused in production; MPS off when URL is empty."""

import os
import subprocess
import sys

import httpx
import pytest

from api.services.mps_service_key_client import MPSServiceKeyClient


def _import_constants(**env) -> subprocess.CompletedProcess:
    full_env = {k: v for k, v in os.environ.items() if k != "OSS_JWT_SECRET"}
    full_env.update(env)
    return subprocess.run(
        [sys.executable, "-c", "import api.constants"],
        env=full_env,
        capture_output=True,
        text=True,
    )


def test_production_refuses_default_jwt_secret():
    result = _import_constants(
        ENVIRONMENT="production", OTP_PEPPER="x", AUTH_PROVIDER="local"
    )
    assert result.returncode != 0
    assert "OSS_JWT_SECRET" in result.stderr


def test_production_accepts_custom_jwt_secret():
    result = _import_constants(
        ENVIRONMENT="production",
        OTP_PEPPER="x",
        AUTH_PROVIDER="local",
        OSS_JWT_SECRET="a-real-secret",
    )
    assert result.returncode == 0, result.stderr


def test_default_secret_allowed_outside_production():
    assert _import_constants(ENVIRONMENT="test").returncode == 0


@pytest.mark.asyncio
async def test_mps_client_does_not_send_when_url_empty():
    client = MPSServiceKeyClient()
    client.base_url = ""
    with pytest.raises(httpx.ConnectError):
        await client.get_service_keys(organization_id=1)
