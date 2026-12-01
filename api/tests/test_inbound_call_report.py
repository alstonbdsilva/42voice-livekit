"""Unit tests for inbound call report email generation and delivery."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from api.enums import CallType
from api.services.inbound_call_report import (
    find_inbound_call_recipient_email,
    format_duration,
    generate_inbound_call_report,
    is_inbound_workflow_run,
    send_inbound_call_report,
)


def test_format_duration():
    assert format_duration(None) == "0s"
    assert format_duration(0) == "0s"
    assert format_duration(45) == "45s"
    assert format_duration(84) == "1m 24s"
    assert format_duration(125.6) == "2m 06s"


def test_is_inbound_workflow_run():
    # Direct CallType enum
    run1 = SimpleNamespace(call_type=CallType.INBOUND, initial_context={})
    assert is_inbound_workflow_run(run1) is True

    # String value
    run2 = SimpleNamespace(call_type="inbound", initial_context={})
    assert is_inbound_workflow_run(run2) is True

    # Via initial_context direction
    run3 = SimpleNamespace(call_type="outbound", initial_context={"direction": "inbound"})
    assert is_inbound_workflow_run(run3) is True

    # Pure outbound
    run4 = SimpleNamespace(call_type=CallType.OUTBOUND, initial_context={"direction": "outbound"})
    assert is_inbound_workflow_run(run4) is False


@pytest.mark.asyncio
async def test_find_inbound_call_recipient_email_from_workflow_user():
    user = SimpleNamespace(email="owner@example.com", full_name="Alice Owner", name="Alice")
    workflow = SimpleNamespace(user=user, user_id=1, organization_id=10)
    run = SimpleNamespace(workflow=workflow, user_id=None)

    email, name = await find_inbound_call_recipient_email(run, organization_id=10)
    assert email == "owner@example.com"
    assert name == "Alice Owner"


@pytest.mark.asyncio
async def test_find_inbound_call_recipient_email_fallback_org_users():
    workflow = SimpleNamespace(user=None, user_id=None, organization_id=10)
    run = SimpleNamespace(workflow=workflow, user_id=None)

    with patch(
        "api.services.inbound_call_report.db_client.get_organization_users",
        AsyncMock(return_value=[SimpleNamespace(email="orguser@example.com", full_name="Org User", name="Org")]),
    ):
        email, name = await find_inbound_call_recipient_email(run, organization_id=10)
        assert email == "orguser@example.com"
        assert name == "Org User"


def test_generate_inbound_call_report():
    workflow = SimpleNamespace(id=42, name="Support Desk Agent")
    run = SimpleNamespace(
        id=101,
        name="WR-TEL-IN-00101",
        workflow=workflow,
        workflow_id=42,
        call_type=CallType.INBOUND,
        is_completed=True,
        created_at=datetime(2026, 10, 23, 10, 0, 0, tzinfo=UTC),
        initial_context={"caller_number": "+15551234567", "called_number": "+18005550000"},
        gathered_context={
            "call_disposition": "completed",
            "customer_name": "Lokesh",
            "issue": "Password Reset",
            "call_id": "call-12345",
        },
        cost_info={"call_duration_seconds": 95},
        usage_info={},
        logs={
            "realtime_feedback_events": [
                {
                    "type": "bot-text",
                    "timestamp": "2026-10-23T10:00:00Z",
                    "payload": {"text": "Hello, thank you for calling support!"},
                },
                {
                    "type": "user-transcription",
                    "timestamp": "2026-10-23T10:00:05Z",
                    "payload": {"text": "I need help resetting my password.", "final": True},
                },
            ]
        },
    )

    subject, plain_text, html_body = generate_inbound_call_report(run, recipient_name="Lokesh")

    # Verify subject
    assert "Inbound Call Conversation: Support Desk Agent - +15551234567" in subject

    # Verify plain text contains metrics, link, and transcript
    assert "+15551234567" in plain_text
    assert "+18005550000" in plain_text
    assert "1m 35s" in plain_text
    assert "Customer Name: Lokesh" in plain_text
    assert "Issue: Password Reset" in plain_text
    assert "/workflow/42/run/101" in plain_text
    assert "Hello, thank you for calling support!" in plain_text
    assert "I need help resetting my password." in plain_text

    # Verify HTML contains redirect button and links
    assert "/workflow/42/run/101" in html_body
    assert "View This Conversation in Voice42" in html_body
    assert "Caller (From):" in html_body
    assert "+15551234567" in html_body
    assert "Password Reset" in html_body


@pytest.mark.asyncio
async def test_send_inbound_call_report_success():
    workflow = SimpleNamespace(id=5, name="Inbound Bot", user=SimpleNamespace(email="admin@example.com", full_name="Admin", name="Admin"))
    run = SimpleNamespace(
        id=202,
        name="WR-TEL-IN-00202",
        workflow=workflow,
        workflow_id=5,
        call_type=CallType.INBOUND,
        is_completed=True,
        created_at=datetime.now(UTC),
        initial_context={"caller_number": "+1234567890"},
        gathered_context={},
        cost_info={"call_duration_seconds": 30},
        usage_info={},
        logs={},
    )

    with patch(
        "api.services.inbound_call_report.db_client.get_workflow_run_with_context",
        AsyncMock(return_value=(run, 1)),
    ), patch(
        "api.services.inbound_call_report.SMTP_PASSWORD",
        "mock_secret_password",
    ), patch(
        "api.services.inbound_call_report.send_email",
        AsyncMock(),
    ) as mock_send_email:
        result = await send_inbound_call_report(202)
        assert result is True
        mock_send_email.assert_awaited_once()
        call_args = mock_send_email.call_args[1]
        assert call_args["to_email"] == "admin@example.com"
        assert "Inbound Call Conversation: Inbound Bot" in call_args["subject"]
        assert "/workflow/5/run/202" in call_args["html_body"]



@pytest.mark.asyncio
async def test_send_inbound_call_report_skips_outbound():
    workflow = SimpleNamespace(id=5, name="Outbound Bot")
    run = SimpleNamespace(
        id=303,
        workflow=workflow,
        workflow_id=5,
        call_type=CallType.OUTBOUND,
        initial_context={"direction": "outbound"},
    )

    with patch(
        "api.services.inbound_call_report.db_client.get_workflow_run_with_context",
        AsyncMock(return_value=(run, 1)),
    ), patch(
        "api.services.inbound_call_report.send_email",
        AsyncMock(),
    ) as mock_send_email:
        result = await send_inbound_call_report(303)
        assert result is False
        mock_send_email.assert_not_awaited()
