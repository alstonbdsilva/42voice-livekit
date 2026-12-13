from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from api.services.auth.depends import (
    ACCOUNT_DISABLED_MESSAGE,
    ORGANIZATION_DISABLED_MESSAGE,
    ensure_account_active,
)


def _user(**kw):
    base = dict(is_superuser=False, is_active=True, selected_organization_id=7)
    base.update(kw)
    return SimpleNamespace(**base)


def _org(active=True):
    return SimpleNamespace(id=7, is_active=active)


@pytest.mark.asyncio
async def test_active_user_in_active_org_passes():
    with patch(
        "api.services.auth.depends.db_client.get_organization_by_id",
        new=AsyncMock(return_value=_org(True)),
    ):
        await ensure_account_active(_user())


@pytest.mark.asyncio
async def test_disabled_user_is_blocked():
    with patch(
        "api.services.auth.depends.db_client.get_organization_by_id",
        new=AsyncMock(return_value=_org(True)),
    ):
        with pytest.raises(HTTPException) as exc:
            await ensure_account_active(_user(is_active=False))
    assert exc.value.status_code == 403
    assert exc.value.detail == ACCOUNT_DISABLED_MESSAGE


@pytest.mark.asyncio
async def test_user_of_disabled_partner_is_blocked_even_if_user_is_active():
    with patch(
        "api.services.auth.depends.db_client.get_organization_by_id",
        new=AsyncMock(return_value=_org(False)),
    ):
        with pytest.raises(HTTPException) as exc:
            await ensure_account_active(_user())
    assert exc.value.status_code == 403
    assert exc.value.detail == ORGANIZATION_DISABLED_MESSAGE


@pytest.mark.asyncio
async def test_superuser_is_never_blocked_by_a_disabled_org():
    lookup = AsyncMock(return_value=_org(False))
    with patch("api.services.auth.depends.db_client.get_organization_by_id", new=lookup):
        await ensure_account_active(_user(is_superuser=True))
    lookup.assert_not_called()


@pytest.mark.asyncio
async def test_superuser_disabled_by_a_developer_is_blocked():
    with pytest.raises(HTTPException) as exc:
        await ensure_account_active(_user(is_superuser=True, is_active=False))
    assert exc.value.status_code == 403
    assert exc.value.detail == ACCOUNT_DISABLED_MESSAGE


@pytest.mark.asyncio
async def test_developer_is_never_blocked():
    await ensure_account_active(
        _user(is_superuser=True, is_developer=True, is_active=False)
    )


@pytest.mark.asyncio
async def test_user_without_org_only_checks_own_flag():
    lookup = AsyncMock()
    with patch("api.services.auth.depends.db_client.get_organization_by_id", new=lookup):
        await ensure_account_active(_user(selected_organization_id=None))
    lookup.assert_not_called()
