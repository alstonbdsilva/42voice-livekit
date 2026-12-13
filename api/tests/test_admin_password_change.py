"""Super admin sets another user's password and the user is emailed the new one."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from api.routes import superuser
from api.routes.superuser import AdminSetPasswordRequest
from api.utils.auth import verify_password


def make_db(target):
    db = MagicMock()
    db.get_user_by_id = AsyncMock(return_value=target)
    db.set_user_password = AsyncMock()
    return db


def target_user(**kw):
    base = dict(id=7, email="client@x.com", full_name="Test One")
    base.update(kw)
    return SimpleNamespace(**base)


ADMIN = SimpleNamespace(id=1, is_superuser=True)


def test_typed_passwords_must_be_8_to_72_bytes_and_blank_means_generate():
    assert AdminSetPasswordRequest(password="").password is None
    assert AdminSetPasswordRequest().password is None
    assert AdminSetPasswordRequest(password="longenough1").password == "longenough1"
    with pytest.raises(ValidationError):
        AdminSetPasswordRequest(password="short")
    with pytest.raises(ValidationError):
        AdminSetPasswordRequest(password="x" * 73)


async def test_typed_password_is_stored_hashed_forced_to_change_and_emailed():
    db = make_db(target_user())
    send = AsyncMock(return_value=True)
    with (
        patch.object(superuser, "db_client", db),
        patch("api.services.email.send_admin_password_change_email", send),
    ):
        result = await superuser.admin_set_user_password(
            7, AdminSetPasswordRequest(password="NewPass#2026"), ADMIN
        )
    stored_hash = db.set_user_password.await_args.args[1]
    assert stored_hash != "NewPass#2026" and verify_password("NewPass#2026", stored_hash)
    kwargs = db.set_user_password.await_args.kwargs
    assert kwargs["must_change_password"] is True
    assert kwargs["audit"]["action"] == "user.password_reset"
    assert kwargs["audit"]["after"] == {"reset": True}
    send.assert_awaited_once()
    assert send.await_args.kwargs["to_email"] == "client@x.com"
    assert send.await_args.kwargs["new_password"] == "NewPass#2026"
    assert result.email_sent is True and result.temporary_password is None
    assert "client@x.com" in result.message


async def test_blank_password_generates_one_and_emails_that_same_password():
    db = make_db(target_user())
    send = AsyncMock(return_value=True)
    with (
        patch.object(superuser, "db_client", db),
        patch("api.services.email.send_admin_password_change_email", send),
    ):
        result = await superuser.admin_set_user_password(7, AdminSetPasswordRequest(), ADMIN)
    emailed = send.await_args.kwargs["new_password"]
    assert len(emailed) >= 12
    assert verify_password(emailed, db.set_user_password.await_args.args[1])
    # The generated password is not echoed back when the email went out.
    assert result.temporary_password is None


async def test_when_the_email_fails_the_admin_gets_the_password_to_pass_on():
    db = make_db(target_user())
    with (
        patch.object(superuser, "db_client", db),
        patch("api.services.email.send_admin_password_change_email", AsyncMock(return_value=False)),
    ):
        result = await superuser.admin_set_user_password(7, AdminSetPasswordRequest(), ADMIN)
    db.set_user_password.assert_awaited_once()
    assert result.success is True and result.email_sent is False
    assert result.temporary_password and verify_password(
        result.temporary_password, db.set_user_password.await_args.args[1]
    )


async def test_cannot_change_own_password_here_or_unknown_or_emailless_users():
    for target, who, status in (
        (None, ADMIN, 404),
        (target_user(id=1), ADMIN, 400),
        (target_user(email=None), ADMIN, 400),
    ):
        db = make_db(target)
        with patch.object(superuser, "db_client", db):
            with pytest.raises(HTTPException) as exc:
                await superuser.admin_set_user_password(7, AdminSetPasswordRequest(), who)
        assert exc.value.status_code == status
        # Nothing was changed.
        db.set_user_password.assert_not_called()
