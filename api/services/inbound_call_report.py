"""Service for generating and dispatching post-call report emails.

Inbound calls are always reported; outbound calls when the agent asks for it.
"""

import html
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from loguru import logger

from api.constants import SMTP_PASSWORD, UI_APP_URL
from api.db import db_client
from api.db.models import WorkflowRunModel
from api.schemas.workflow_configurations import (
    MAX_CALL_REPORT_EMAIL_LENGTH,
    MAX_CALL_REPORT_EMAILS,
    REPORT_EMAIL_PATTERN,
)
from api.services.email import send_email
from api.services.workflow.qa.conversation import (
    build_conversation_structure,
    format_transcript,
)


def format_duration(seconds: Optional[float]) -> str:
    """Format duration in seconds into a friendly string (e.g. 1m 24s)."""
    if seconds is None:
        return "0s"
    try:
        total_seconds = int(round(float(seconds)))
    except (ValueError, TypeError):
        return "0s"

    minutes = total_seconds // 60
    remaining_secs = total_seconds % 60
    if minutes > 0:
        return f"{minutes}m {remaining_secs:02d}s"
    return f"{remaining_secs}s"


def is_inbound_workflow_run(workflow_run: WorkflowRunModel) -> bool:
    """Check if the given workflow run is an inbound call."""
    call_type = getattr(workflow_run, "call_type", "")
    if hasattr(call_type, "value"):
        call_type = call_type.value

    initial_ctx = workflow_run.initial_context or {}
    return (
        str(call_type).lower() in ("inbound", "calltype.inbound")
        or str(initial_ctx.get("direction", "")).lower() == "inbound"
    )


async def find_inbound_call_recipient_email(
    workflow_run: WorkflowRunModel,
    organization_id: Optional[int] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """Resolve the user email and display name for this workflow run's account."""
    workflow = workflow_run.workflow

    # 1. From eager-loaded workflow.user
    if workflow:
        user = getattr(workflow, "user", None)
        if user and getattr(user, "email", None):
            user_name = getattr(user, "full_name", None) or getattr(user, "name", None) or "User"
            return user.email, user_name

        # 2. Query user by workflow.user_id if present
        user_id = getattr(workflow, "user_id", None)
        if user_id:
            db_user = await db_client.get_user_by_id(user_id)
            if db_user and db_user.email:
                user_name = db_user.full_name or db_user.name or "User"
                return db_user.email, user_name

    # 3. Query user by workflow_run.user_id if present
    run_user_id = getattr(workflow_run, "user_id", None)
    if run_user_id:
        db_user = await db_client.get_user_by_id(run_user_id)
        if db_user and db_user.email:
            user_name = db_user.full_name or db_user.name or "User"
            return db_user.email, user_name

    # 4. Fallback to organization members
    org_id = organization_id or (workflow.organization_id if workflow else None)
    if org_id:
        try:
            org_users = await db_client.get_organization_users(org_id)
            for u in org_users:
                if u.email:
                    user_name = u.full_name or u.name or "User"
                    return u.email, user_name
        except Exception as e:
            logger.warning(f"Error finding organization users for org {org_id}: {e}")

    return None, None


def _name_from_email(email: str) -> str:
    return email.split("@")[0].replace(".", " ").replace("_", " ").title() or "there"


async def get_extra_report_recipients(
    workflow_run_id: int, organization_id: Optional[int]
) -> List[str]:
    """Extra report addresses set on the agent, as published for this run.

    Read from the configuration snapshot the run was started with, so they follow
    the same publish rules as every other agent setting. Never raises: a problem
    here must not stop the owner's email.
    """
    if not organization_id:
        return []
    try:
        config = await db_client.get_workflow_run_configurations(
            workflow_run_id, organization_id
        )
    except Exception as e:
        logger.warning(
            f"Could not load call report recipients for run {workflow_run_id}: {e}"
        )
        return []
    raw = config.get("call_report_emails") if isinstance(config, dict) else None
    if not isinstance(raw, list):
        return []
    found: List[str] = []
    for item in raw:
        if not isinstance(item, str):
            continue
        address = item.strip()
        if (
            address
            and len(address) <= MAX_CALL_REPORT_EMAIL_LENGTH
            and REPORT_EMAIL_PATTERN.match(address)
            and address.lower() not in {a.lower() for a in found}
        ):
            found.append(address)
    return found[:MAX_CALL_REPORT_EMAILS]


def _call_seconds(workflow_run: WorkflowRunModel) -> float:
    seconds = (workflow_run.cost_info or {}).get("call_duration_seconds")
    if seconds is None:
        seconds = (workflow_run.usage_info or {}).get("call_duration_seconds")
    try:
        return float(seconds or 0)
    except (TypeError, ValueError):
        return 0.0


async def wants_outbound_report(
    workflow_run: WorkflowRunModel, organization_id: Optional[int]
) -> bool:
    """Whether this outbound call's agent asked for a report.

    Only calls that connected are reported, so unanswered dials of a campaign
    do not each send an email. Never raises.
    """
    if not organization_id or _call_seconds(workflow_run) <= 0:
        return False
    try:
        config = await db_client.get_workflow_run_configurations(
            workflow_run.id, organization_id
        )
    except Exception as e:
        logger.warning(
            f"Could not load call report settings for run {workflow_run.id}: {e}"
        )
        return False
    return isinstance(config, dict) and config.get("call_report_outbound") is True


def extract_conversation_turns(logs: dict) -> List[Dict[str, Any]]:
    """Extract conversation turns flexibly from logs, supporting RTF and standard schemas."""
    rtf_events = logs.get("realtime_feedback_events") or []
    if not rtf_events:
        return []

    # First attempt: standard build_conversation_structure
    try:
        turns = build_conversation_structure(rtf_events)
        if turns:
            return turns
    except Exception as e:
        logger.debug(f"build_conversation_structure raised: {e}; falling back to flexible parser")

    # Flexible fallback parser
    turns = []
    start_time = None
    for event in rtf_events:
        evt_type = str(event.get("type", "")).lower()
        payload = event.get("payload") or {}
        text = payload.get("text") or event.get("text") or ""
        if not text:
            continue

        ts_str = payload.get("timestamp") or event.get("timestamp")
        evt_time = None
        if ts_str:
            try:
                evt_time = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
            except Exception:
                pass

        if start_time is None and evt_time:
            start_time = evt_time

        time_sec = (evt_time - start_time).total_seconds() if (start_time and evt_time) else 0.0

        if evt_type in ("rtf-bot-text", "bot-text", "bot", "assistant"):
            turns.append({
                "speaker": "assistant",
                "text": text,
                "time_from_start_seconds": round(max(0.0, time_sec), 1),
            })
        elif evt_type in ("rtf-user-transcription", "user-transcription", "user"):
            if payload.get("final", True):  # Default to True if not specified
                turns.append({
                    "speaker": "user",
                    "text": text,
                    "time_from_start_seconds": round(max(0.0, time_sec), 1),
                })
        elif evt_type in ("function-call", "tool_call", "tool"):
            turns.append({
                "speaker": "tool_call",
                "text": payload.get("function_name") or text,
                "time_from_start_seconds": round(max(0.0, time_sec), 1),
            })

    return turns


def generate_inbound_call_report(
    workflow_run: WorkflowRunModel,
    recipient_name: Optional[str] = "User",
) -> Tuple[str, str, str]:
    """Generate the subject, plain text body, and HTML body for a call report.

    Returns:
        Tuple of (subject, plain_text_body, html_body)
    """
    workflow = workflow_run.workflow
    workflow_name = (workflow.name if workflow and workflow.name else "Voice Agent").strip()
    workflow_id = workflow_run.workflow_id
    run_id = workflow_run.id
    run_name = workflow_run.name or f"Run #{run_id}"

    initial_ctx = workflow_run.initial_context or {}
    gathered_ctx = workflow_run.gathered_context or {}
    cost_info = workflow_run.cost_info or {}
    usage_info = workflow_run.usage_info or {}
    logs = workflow_run.logs or {}

    # Caller & Called numbers
    inbound_webhook = logs.get("inbound_webhook") or {}
    raw_webhook = inbound_webhook.get("raw_webhook_data") or {}
    caller_number = (
        initial_ctx.get("caller_number")
        or raw_webhook.get("From")
        or raw_webhook.get("from")
        or raw_webhook.get("caller")
        or "Unknown"
    )
    called_number = (
        initial_ctx.get("called_number")
        or raw_webhook.get("To")
        or raw_webhook.get("to")
        or "Unknown"
    )

    # The "customer" is whoever was on the other end of the agent.
    inbound = is_inbound_workflow_run(workflow_run)
    if not inbound:
        customer = initial_ctx.get("phone_number") or called_number
        own_line = initial_ctx.get("caller_number") or "Unknown"
        caller_number, called_number = own_line, customer
    other_number = caller_number if inbound else called_number
    direction = "Inbound" if inbound else "Outbound"
    other_party = "Caller" if inbound else "Customer"
    article = "an inbound" if inbound else "an outbound"
    from_label = "Caller (From):" if inbound else "Our Line (From):"
    to_label = "Phone Line (To):" if inbound else "Customer (To):"

    # Duration
    duration_val = cost_info.get("call_duration_seconds")
    if duration_val is None:
        duration_val = usage_info.get("call_duration_seconds")
    formatted_duration = format_duration(duration_val)

    # Disposition
    disposition = (
        gathered_ctx.get("mapped_call_disposition")
        or gathered_ctx.get("call_disposition")
        or ("Completed" if workflow_run.is_completed else "Ended")
    )

    # Timestamp
    created_at = workflow_run.created_at
    if isinstance(created_at, datetime):
        formatted_date = created_at.strftime("%B %d, %Y, %I:%M %p UTC")
    else:
        formatted_date = str(created_at) if created_at else "Recently"

    # Direct URL to the conversation
    conversation_url = (
        f"{UI_APP_URL.rstrip('/')}/workflow/{workflow_id}/run/{run_id}"
    )

    # Gathered variables (filter technical metadata)
    technical_keys = {
        "call_id",
        "call_disposition",
        "mapped_call_disposition",
        "sip_call_id",
        "stream_sid",
        "call_sid",
        "parent_call_sid",
    }
    extracted_data: Dict[str, Any] = {}
    for k, v in gathered_ctx.items():
        if k not in technical_keys and v is not None and v != "":
            extracted_data[k] = v

    # Extract conversation dialogue turns
    conversation_turns = extract_conversation_turns(logs)

    subject = f"{direction} Call Conversation: {workflow_name} - {other_number}"

    # -------------------------------------------------------------------------
    # Plain text body
    # -------------------------------------------------------------------------
    plain_lines = [
        f"{direction.upper()} CALL CONVERSATION DETAILS",
        f"==================================================",
        f"Agent:        {workflow_name}",
        f"Call ID:      #{run_id} ({run_name})",
        f"From:         {caller_number}",
        f"To:           {called_number}",
        f"Date/Time:    {formatted_date}",
        f"Duration:     {formatted_duration}",
        f"Status:       {disposition}",
        f"==================================================",
        "",
    ]

    if extracted_data:
        plain_lines.append("COLLECTED INFORMATION FROM THIS CALL:")
        plain_lines.append("--------------------------------------------------")
        for k, v in extracted_data.items():
            field_name = k.replace("_", " ").title()
            plain_lines.append(f"- {field_name}: {v}")
        plain_lines.append("")

    if conversation_turns:
        plain_lines.append("CONVERSATION TRANSCRIPT:")
        plain_lines.append("--------------------------------------------------")
        for turn in conversation_turns:
            speaker = turn.get("speaker", "")
            text = turn.get("text", "")
            time_sec = turn.get("time_from_start_seconds", 0)
            speaker_label = other_party if speaker == "user" else ("Agent" if speaker == "assistant" else "Tool")
            plain_lines.append(f"[{time_sec:.1f}s] {speaker_label}: {text}")
        plain_lines.append("")
    else:
        plain_lines.append("No conversation transcript recorded for this call.\n")

    plain_lines.extend([
        "--------------------------------------------------",
        f"View This Conversation & Audio Recording:",
        conversation_url,
        "--------------------------------------------------",
    ])
    plain_text_body = "\n".join(plain_lines)

    # -------------------------------------------------------------------------
    # HTML body
    # -------------------------------------------------------------------------
    # Extracted data HTML rows
    extracted_rows_html = ""
    if extracted_data:
        for k, v in extracted_data.items():
            field_label = html.escape(k.replace("_", " ").title())
            val_str = html.escape(str(v))
            extracted_rows_html += f"""
            <tr style="border-bottom: 1px solid #e2e8f0;">
                <td style="padding: 10px 14px; font-weight: 600; color: #475569; width: 35%;">{field_label}</td>
                <td style="padding: 10px 14px; color: #0f172a; font-family: monospace; background: #f8fafc;">{val_str}</td>
            </tr>
            """

    # Conversation turns HTML
    transcript_html = ""
    if conversation_turns:
        for turn in conversation_turns:
            speaker = turn.get("speaker", "")
            text = html.escape(str(turn.get("text", "")))
            time_sec = turn.get("time_from_start_seconds", 0)

            if speaker == "user":
                transcript_html += f"""
                <div style="margin-bottom: 12px; display: flex; flex-direction: column; align-items: flex-start;">
                    <span style="font-size: 11px; font-weight: 600; color: #64748b; margin-bottom: 3px; margin-left: 4px;">{other_party} ({time_sec:.1f}s)</span>
                    <div style="background-color: #f1f5f9; color: #0f172a; border-radius: 12px 12px 12px 2px; padding: 10px 14px; font-size: 14px; line-height: 1.5; max-width: 85%; border: 1px solid #e2e8f0;">
                        {text}
                    </div>
                </div>
                """
            elif speaker == "assistant":
                transcript_html += f"""
                <div style="margin-bottom: 12px; display: flex; flex-direction: column; align-items: flex-end;">
                    <span style="font-size: 11px; font-weight: 600; color: #2563eb; margin-bottom: 3px; margin-right: 4px;">Agent ({time_sec:.1f}s)</span>
                    <div style="background-color: #eff6ff; color: #1e3a8a; border-radius: 12px 12px 2px 12px; padding: 10px 14px; font-size: 14px; line-height: 1.5; max-width: 85%; border: 1px solid #bfdbfe;">
                        {text}
                    </div>
                </div>
                """
            elif speaker == "tool_call":
                transcript_html += f"""
                <div style="margin: 8px 0; text-align: center;">
                    <span style="display: inline-block; font-size: 11px; background: #f8fafc; border: 1px dashed #cbd5e1; padding: 3px 10px; border-radius: 12px; color: #64748b;">
                        &#9889; Tool: {text}
                    </span>
                </div>
                """
    else:
        transcript_html = """
        <p style="color: #64748b; font-size: 14px; font-style: italic; margin: 12px 0;">
            No conversation transcript recorded for this call.
        </p>
        """

    safe_workflow_name = html.escape(workflow_name)
    safe_caller = html.escape(str(caller_number))
    safe_other = html.escape(str(other_number))
    safe_called = html.escape(str(called_number))
    safe_disposition = html.escape(str(disposition))
    safe_date = html.escape(formatted_date)
    safe_recipient_name = html.escape(recipient_name or "User")

    html_body = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{direction} Call Conversation</title>
</head>
<body style="margin: 0; padding: 0; background-color: #f8fafc; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; color: #0f172a; -webkit-font-smoothing: antialiased;">
    <div style="max-width: 640px; margin: 30px auto; background-color: #ffffff; border-radius: 12px; overflow: hidden; box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.05), 0 2px 4px -2px rgba(0, 0, 0, 0.05); border: 1px solid #e2e8f0;">
        
        <!-- Header -->
        <div style="background: linear-gradient(135deg, #1e293b 0%, #0f172a 100%); padding: 28px 32px; color: #ffffff;">
            <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px;">
                <span style="font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 1.5px; background: #2563eb; color: #ffffff; padding: 4px 10px; border-radius: 20px;">
                    {direction} Conversation
                </span>
                <span style="font-size: 13px; color: #94a3b8;">
                    Call #{run_id}
                </span>
            </div>
            <h1 style="margin: 8px 0 4px 0; font-size: 22px; font-weight: 700; color: #ffffff;">
                {safe_workflow_name}
            </h1>
            <p style="margin: 0; font-size: 13px; color: #cbd5e1;">
                {other_party}: <strong style="color: #ffffff;">{safe_other}</strong> &bull; {safe_date}
            </p>
        </div>

        <div style="padding: 32px;">
            <p style="margin-top: 0; margin-bottom: 20px; font-size: 15px; color: #334155;">
                Hello {safe_recipient_name}, {article} call was just completed. Here are the conversation details from this call:
            </p>

            <!-- Key Metrics Table -->
            <div style="background-color: #f8fafc; border-radius: 10px; border: 1px solid #e2e8f0; padding: 20px; margin-bottom: 24px;">
                <table style="width: 100%; border-collapse: collapse; font-size: 14px;">
                    <tr>
                        <td style="padding: 6px 0; color: #64748b; font-weight: 500;">{from_label}</td>
                        <td style="padding: 6px 0; color: #0f172a; font-weight: 600; text-align: right;">{safe_caller}</td>
                    </tr>
                    <tr>
                        <td style="padding: 6px 0; color: #64748b; font-weight: 500;">{to_label}</td>
                        <td style="padding: 6px 0; color: #0f172a; font-weight: 600; text-align: right;">{safe_called}</td>
                    </tr>
                    <tr>
                        <td style="padding: 6px 0; color: #64748b; font-weight: 500;">Call Duration:</td>
                        <td style="padding: 6px 0; color: #0f172a; font-weight: 600; text-align: right;">{formatted_duration}</td>
                    </tr>
                    <tr>
                        <td style="padding: 6px 0; color: #64748b; font-weight: 500;">Call Outcome:</td>
                        <td style="padding: 6px 0; text-align: right;">
                            <span style="background-color: #dbeafe; color: #1e40af; font-weight: 600; font-size: 12px; padding: 2px 8px; border-radius: 6px;">
                                {safe_disposition}
                            </span>
                        </td>
                    </tr>
                </table>
            </div>

            <!-- Primary Action Button -->
            <div style="text-align: center; margin: 28px 0;">
                <a href="{conversation_url}" style="background-color: #2563eb; color: #ffffff; padding: 14px 28px; text-decoration: none; border-radius: 8px; font-weight: 600; font-size: 15px; display: inline-block; box-shadow: 0 4px 6px -1px rgba(37, 99, 235, 0.25);">
                    View This Conversation in Voice42 &rarr;
                </a>
                <p style="margin: 8px 0 0 0; font-size: 12px; color: #94a3b8;">
                    Listen to audio playback, inspect logs, and view token usage
            </div>

            {"<!-- Collected Information Section -->" if extracted_data else ""}
            {f'''
            <div style="margin-bottom: 28px;">
                <h3 style="margin: 0 0 12px 0; font-size: 15px; font-weight: 700; color: #0f172a; border-bottom: 1px solid #e2e8f0; padding-bottom: 6px;">
                    Collected Call Information
                </h3>
                <table style="width: 100%; border-collapse: collapse; font-size: 13px; border: 1px solid #e2e8f0; border-radius: 6px; overflow: hidden;">
                    {extracted_rows_html}
                </table>
            </div>
            ''' if extracted_data else ''}

            <!-- Transcript Section -->
            <div style="margin-bottom: 24px;">
                <h3 style="margin: 0 0 12px 0; font-size: 15px; font-weight: 700; color: #0f172a; border-bottom: 1px solid #e2e8f0; padding-bottom: 6px;">
                    Conversation Transcript
                </h3>
                <div style="background: #ffffff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 18px; max-height: 420px; overflow-y: auto;">
                    {transcript_html}
                </div>
            </div>

            <!-- Bottom redirect button -->
            <div style="text-align: center; margin-top: 24px; padding-top: 16px; border-top: 1px solid #f1f5f9;">
                <a href="{conversation_url}" style="font-size: 13px; color: #2563eb; text-decoration: none; font-weight: 600;">
                    Open conversation in browser ({conversation_url}) &rarr;
                </a>
            </div>

        </div>

        <!-- Footer -->
        <div style="background-color: #f8fafc; border-top: 1px solid #e2e8f0; padding: 20px 32px; text-align: center; font-size: 12px; color: #94a3b8;">
            <p style="margin: 0 0 4px 0;">This automated report was generated by Voice42 for workflow: <strong>{safe_workflow_name}</strong>.</p>
            <p style="margin: 0;">&copy; Voice42 AI Platform</p>
        </div>

    </div>
</body>
</html>
"""

    return subject, plain_text_body, html_body


async def send_inbound_call_report(
    workflow_run_id: int,
    override_to_email: Optional[str] = None,
) -> bool:
    """Email the call report to the agent owner and the extra recipients.

    Args:
        workflow_run_id: ID of the workflow run to report on.
        override_to_email: Optional email to override the recipient (e.g. for testing).

    Returns:
        True if email was successfully sent, False otherwise.
    """
    try:
        workflow_run, organization_id = await db_client.get_workflow_run_with_context(
            workflow_run_id
        )
        if not workflow_run:
            logger.warning(
                f"Workflow run {workflow_run_id} not found; skipping inbound call report."
            )
            return False

        if (
            not override_to_email
            and not is_inbound_workflow_run(workflow_run)
            and not await wants_outbound_report(workflow_run, organization_id)
        ):
            logger.debug(
                f"Outbound run {workflow_run_id} needs no email report; skipping."
            )
            return False

        # Resolve recipients: the account owner first, then any extra addresses
        # configured on the agent (Settings > Email Reports). A test override
        # goes to that one address only.
        recipients: List[Tuple[str, str]] = []
        if override_to_email:
            recipients.append((override_to_email, "User"))
        else:
            owner_email, owner_name = await find_inbound_call_recipient_email(
                workflow_run, organization_id
            )
            if owner_email:
                recipients.append((owner_email, owner_name or "User"))
            for extra in await get_extra_report_recipients(
                workflow_run_id, organization_id
            ):
                if extra.lower() not in {r[0].lower() for r in recipients}:
                    recipients.append((extra, _name_from_email(extra)))

        if not recipients:
            logger.warning(
                f"No recipient email found for run {workflow_run_id} (org {organization_id}); skipping report."
            )
            return False

        if not SMTP_PASSWORD:
            logger.info(
                f"SMTP_PASSWORD not configured; skipping call report email to "
                f"{', '.join(r[0] for r in recipients)}."
            )
            return False

        # One message per person, so nobody sees the other recipients' addresses
        # and one bad address cannot stop the rest.
        sent_any = False
        for recipient_email, recipient_name in recipients:
            try:
                subject, plain_text, html_content = generate_inbound_call_report(
                    workflow_run, recipient_name=recipient_name
                )
                logger.info(
                    f"Sending call report email for run {workflow_run_id} to {recipient_email}..."
                )
                await send_email(
                    to_email=recipient_email,
                    subject=subject,
                    body=plain_text,
                    html_body=html_content,
                )
                logger.info(
                    f"Call report email successfully sent for run {workflow_run_id} to {recipient_email}."
                )
                sent_any = True
            except Exception as e:
                logger.error(
                    f"Failed to send call report email for run {workflow_run_id} "
                    f"to {recipient_email}: {e}",
                    exc_info=True,
                )
        return sent_any

    except Exception as e:
        logger.error(
            f"Failed to send call report email for run {workflow_run_id}: {e}",
            exc_info=True,
        )
        return False
