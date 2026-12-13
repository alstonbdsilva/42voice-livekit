import pytest
from unittest.mock import AsyncMock, patch

from api.utils.auth import generate_temporary_password, hash_password, verify_password
from api.routes.superuser import CreatePartnerRequest, CreateUserRequest
from api.routes.partner import CreatePartnerUserRequest


def test_generate_temporary_password():
    pwd = generate_temporary_password(12)
    assert len(pwd) == 12
    assert any(c.isupper() for c in pwd)
    assert any(c.islower() for c in pwd)
    assert any(c.isdigit() for c in pwd)

    hashed = hash_password(pwd)
    assert verify_password(pwd, hashed)
    assert not verify_password("wrong_pwd", hashed)


def test_create_partner_request_optional_password():
    req = CreatePartnerRequest(name="Test Partner", email="partner@example.com")
    assert req.password is None

    req_with_pwd = CreatePartnerRequest(
        name="Test Partner", email="partner@example.com", password="custom_password"
    )
    assert req_with_pwd.password == "custom_password"


def test_create_user_request_optional_password():
    req = CreateUserRequest(email="client@example.com")
    assert req.password is None


def test_create_partner_user_request_has_no_password():
    # Partners can't choose a client's password; the client gets a temporary one by email.
    req = CreatePartnerUserRequest(email="client@example.com", password="Chosen12345!")
    assert not hasattr(req, "password")


@pytest.mark.asyncio
async def test_send_welcome_credentials_email_success():
    from api.services.email import send_welcome_credentials_email

    with patch("api.services.email.send_email", new_callable=AsyncMock) as mock_send:
        ok = await send_welcome_credentials_email(
            to_email="newuser@example.com",
            temporary_password="TempPass12345",
            recipient_name="Jane Doe",
            role_label="Partner Administrator",
        )
        assert ok is True
        mock_send.assert_awaited_once()
        call_kwargs = mock_send.call_args.kwargs
        assert call_kwargs["to_email"] == "newuser@example.com"
        assert "Welcome to 42Voice" in call_kwargs["subject"]
        assert "TempPass12345" in call_kwargs["body"]
        assert "TempPass12345" in call_kwargs["html_body"]
        assert "Mandatory Password Change" in call_kwargs["html_body"]
