"""Extra post-call report recipients configured per agent (Settings > Email Reports)."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import ValidationError

from api.enums import CallType
from api.schemas.workflow_configurations import (
    MAX_CALL_REPORT_EMAILS,
    WorkflowConfigurationDefaults,
)
from api.services import inbound_call_report as report


def make_run():
    workflow = SimpleNamespace(
        id=5,
        name="Inbound Bot",
        user=SimpleNamespace(email="owner@example.com", full_name="Owner One", name="Owner"),
    )
    return SimpleNamespace(
        id=202,
        name="WR-202",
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


def patched(run, config, send=None):
    return (
        patch.object(
            report.db_client,
            "get_workflow_run_with_context",
            AsyncMock(return_value=(run, 1)),
        ),
        patch.object(
            report.db_client,
            "get_workflow_run_configurations",
            AsyncMock(return_value=config),
        ),
        patch.object(report, "SMTP_PASSWORD", "secret"),
        patch.object(report, "send_email", send or AsyncMock()),
    )


# --------------------------------------------------------------------------
# saving the setting
# --------------------------------------------------------------------------


def test_addresses_are_trimmed_lowercased_and_deduplicated():
    config = WorkflowConfigurationDefaults(
        call_report_emails=[" Sales@Example.com ", "sales@example.com", "", "boss@corp.in"]
    )
    assert config.call_report_emails == ["sales@example.com", "boss@corp.in"]


def test_default_is_no_extra_recipients():
    assert WorkflowConfigurationDefaults().call_report_emails == []


@pytest.mark.parametrize("bad", ["not-an-email", "a@b", "two@x.com, three@x.com", "sp ace@x.com"])
def test_invalid_addresses_are_rejected_on_save(bad):
    with pytest.raises(ValidationError):
        WorkflowConfigurationDefaults(call_report_emails=[bad])


def test_too_many_addresses_are_rejected():
    many = [f"user{i}@example.com" for i in range(MAX_CALL_REPORT_EMAILS + 1)]
    with pytest.raises(ValidationError):
        WorkflowConfigurationDefaults(call_report_emails=many)


# --------------------------------------------------------------------------
# reading the setting for a finished call
# --------------------------------------------------------------------------


async def test_reads_valid_addresses_from_the_runs_published_configuration():
    config = {"call_report_emails": ["a@x.com", "A@x.com", "bad", 5, " b@y.org "]}
    with patch.object(
        report.db_client, "get_workflow_run_configurations", AsyncMock(return_value=config)
    ) as load:
        found = await report.get_extra_report_recipients(202, 1)
    assert found == ["a@x.com", "b@y.org"]
    # Scoped to the run's organization.
    load.assert_awaited_once_with(202, 1)


async def test_no_organization_or_missing_key_means_nobody_extra():
    assert await report.get_extra_report_recipients(202, None) == []
    with patch.object(
        report.db_client, "get_workflow_run_configurations", AsyncMock(return_value={})
    ):
        assert await report.get_extra_report_recipients(202, 1) == []


async def test_a_failure_loading_the_setting_never_raises():
    with patch.object(
        report.db_client,
        "get_workflow_run_configurations",
        AsyncMock(side_effect=RuntimeError("db down")),
    ):
        assert await report.get_extra_report_recipients(202, 1) == []


# --------------------------------------------------------------------------
# sending
# --------------------------------------------------------------------------


async def test_owner_and_each_extra_address_get_their_own_copy():
    send = AsyncMock()
    ctx = patched(make_run(), {"call_report_emails": ["sales@corp.com", "boss@corp.com"]}, send)
    with ctx[0], ctx[1], ctx[2], ctx[3]:
        assert await report.send_inbound_call_report(202) is True

    to = [c.kwargs["to_email"] for c in send.await_args_list]
    assert to == ["owner@example.com", "sales@corp.com", "boss@corp.com"]
    # One message each: nobody sees the others' addresses.
    for call in send.await_args_list:
        assert call.kwargs["to_email"] not in {
            a for a in to if a != call.kwargs["to_email"]
        }
        assert "/workflow/5/run/202" in call.kwargs["html_body"]
    assert "Hello Owner One" in send.await_args_list[0].kwargs["html_body"]
    assert "Hello Sales" in send.await_args_list[1].kwargs["html_body"]


async def test_the_owner_is_not_emailed_twice_if_also_listed():
    send = AsyncMock()
    ctx = patched(make_run(), {"call_report_emails": ["Owner@Example.com", "x@y.com"]}, send)
    with ctx[0], ctx[1], ctx[2], ctx[3]:
        await report.send_inbound_call_report(202)
    assert [c.kwargs["to_email"] for c in send.await_args_list] == [
        "owner@example.com",
        "x@y.com",
    ]


async def test_without_extra_addresses_only_the_owner_is_emailed_as_before():
    send = AsyncMock()
    ctx = patched(make_run(), {}, send)
    with ctx[0], ctx[1], ctx[2], ctx[3]:
        assert await report.send_inbound_call_report(202) is True
    send.assert_awaited_once()
    assert send.await_args.kwargs["to_email"] == "owner@example.com"


async def test_one_failing_address_does_not_stop_the_others():
    async def flaky(**kwargs):
        if kwargs["to_email"] == "bad@corp.com":
            raise RuntimeError("mailbox rejected")

    send = AsyncMock(side_effect=flaky)
    ctx = patched(make_run(), {"call_report_emails": ["bad@corp.com", "good@corp.com"]}, send)
    with ctx[0], ctx[1], ctx[2], ctx[3]:
        assert await report.send_inbound_call_report(202) is True
    assert [c.kwargs["to_email"] for c in send.await_args_list] == [
        "owner@example.com",
        "bad@corp.com",
        "good@corp.com",
    ]


async def test_extra_addresses_still_get_the_report_when_the_owner_has_no_email():
    run = make_run()
    run.workflow.user = SimpleNamespace(email=None, full_name=None, name=None)
    run.workflow.user_id = None
    run.workflow.organization_id = None
    send = AsyncMock()
    ctx = patched(run, {"call_report_emails": ["team@corp.com"]}, send)
    with ctx[0], ctx[1], ctx[2], ctx[3]:
        assert await report.send_inbound_call_report(202) is True
    assert [c.kwargs["to_email"] for c in send.await_args_list] == ["team@corp.com"]


async def test_nothing_is_sent_when_email_is_not_configured_on_the_server():
    send = AsyncMock()
    ctx = patched(make_run(), {"call_report_emails": ["a@b.com"]}, send)
    with ctx[0], ctx[1], patch.object(report, "SMTP_PASSWORD", ""), ctx[3]:
        assert await report.send_inbound_call_report(202) is False
    send.assert_not_called()


async def test_a_test_override_goes_to_that_address_only():
    send = AsyncMock()
    ctx = patched(make_run(), {"call_report_emails": ["a@b.com"]}, send)
    with ctx[0], ctx[1], ctx[2], ctx[3]:
        await report.send_inbound_call_report(202, override_to_email="me@test.com")
    assert [c.kwargs["to_email"] for c in send.await_args_list] == ["me@test.com"]


# --------------------------------------------------------------------------
# outbound calls
# --------------------------------------------------------------------------


def make_outbound_run(seconds=40):
    run = make_run()
    run.call_type = CallType.OUTBOUND
    run.initial_context = {"phone_number": "+64211234567", "caller_number": "+6490000000"}
    run.cost_info = {}
    run.usage_info = {"call_duration_seconds": seconds}
    return run


@pytest.mark.parametrize(
    "config, seconds, expected",
    [
        ({}, 40, False),  # off unless the agent asks
        ({"call_report_outbound": False}, 40, False),
        ({"call_report_outbound": True}, 40, True),
        ({"call_report_outbound": True}, 0, False),  # nobody answered
    ],
)
async def test_outbound_calls_are_reported_only_when_asked_and_answered(
    config, seconds, expected
):
    send = AsyncMock()
    ctx = patched(make_outbound_run(seconds), config, send)
    with ctx[0], ctx[1], ctx[2], ctx[3]:
        assert await report.send_inbound_call_report(202) is expected
    assert send.await_count == (1 if expected else 0)


async def test_an_outbound_report_names_the_customer_not_a_caller():
    send = AsyncMock()
    ctx = patched(make_outbound_run(), {"call_report_outbound": True}, send)
    with ctx[0], ctx[1], ctx[2], ctx[3]:
        await report.send_inbound_call_report(202)
    mail = send.await_args.kwargs
    assert mail["subject"] == "Outbound Call Conversation: Inbound Bot - +64211234567"
    assert "Outbound Conversation" in mail["html_body"]
    assert "an outbound call was just completed" in mail["html_body"]
    assert "Customer (To):" in mail["html_body"]
    assert "Inbound Conversation" not in mail["html_body"]


def test_outbound_reports_are_off_by_default():
    assert WorkflowConfigurationDefaults().call_report_outbound is False

