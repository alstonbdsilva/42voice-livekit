from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from api.routes.main import router
from fastapi import FastAPI

app = FastAPI()
app.include_router(router, prefix="/api/v1")
client = TestClient(app)


def test_send_test_email_without_password_returns_500():
    """Test that sending email fails gracefully if SMTP_PASSWORD is not set."""
    with patch("api.services.email.SMTP_PASSWORD", ""):
        response = client.post(
            "/api/v1/email/send-test",
            json={
                "to_email": "test@example.com",
                "subject": "Test",
                "body": "Test message",
            },
        )
        assert response.status_code == 500
        assert "SMTP_PASSWORD is not configured" in response.json()["detail"]


def test_send_test_email_success():
    """Test successful email dispatch using mocked SMTP_SSL."""
    with patch("api.services.email.SMTP_PASSWORD", "re_123456789"):
        with patch("smtplib.SMTP_SSL") as mock_smtp_ssl:
            mock_server = MagicMock()
            mock_smtp_ssl.return_value.__enter__.return_value = mock_server

            response = client.post(
                "/api/v1/email/send-test",
                json={
                    "to_email": "test@example.com",
                    "subject": "Test Email",
                    "body": "Test Body",
                },
            )

            assert response.status_code == 200
            data = response.json()
            assert data["status"] == "success"
            assert data["to_email"] == "test@example.com"
            mock_server.login.assert_called_once_with("resend", "re_123456789")
            mock_server.send_message.assert_called_once()
