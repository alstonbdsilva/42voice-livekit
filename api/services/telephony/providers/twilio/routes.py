"""Twilio telephony routes (webhooks, status callbacks, answer URLs).

Mounted under ``/api/v1/telephony`` by ``api.routes.telephony`` via the
provider registry — see ProviderSpec.router.
"""

import json

from fastapi import APIRouter, HTTPException, Request
from loguru import logger
from pipecat.utils.run_context import set_current_run_id
from starlette.responses import HTMLResponse

from api.db import db_client
from api.services.telephony.call_transfer_manager import get_call_transfer_manager
from api.services.telephony.factory import get_telephony_provider_for_run
from api.services.telephony.status_processor import (
    StatusCallbackRequest,
    _process_status_update,
)
from api.services.telephony.warm_transfer import (
    classify_confirmation_digit,
    destination_leg_matches,
    is_warm_context,
    publish_warm_accept,
    publish_warm_failure,
    twilio_conference_twiml,
    twilio_gather_twiml,
    twilio_hangup_twiml,
)
from api.utils.common import get_backend_endpoints

router = APIRouter()


def _twiml_response(content: str) -> HTMLResponse:
    return HTMLResponse(content=content, media_type="application/xml")


async def _twilio_transfer_provider(transfer_context):
    if not transfer_context or not transfer_context.workflow_run_id:
        return None
    workflow_run = await db_client.get_workflow_run_by_id(
        transfer_context.workflow_run_id
    )
    if not workflow_run:
        return None
    workflow = await db_client.get_workflow_by_id(workflow_run.workflow_id)
    if not workflow:
        return None
    return await get_telephony_provider_for_run(
        workflow_run, workflow.organization_id
    )


async def _verify_twilio_transfer_request(request: Request, transfer_context) -> bool:
    provider = await _twilio_transfer_provider(transfer_context)
    if not provider:
        return False
    form_data = dict(await request.form())
    return await provider.verify_inbound_signature(
        str(request.url), form_data, dict(request.headers)
    )


@router.post("/twilio/warm-transfer/{transfer_id}", include_in_schema=False)
async def handle_twilio_warm_transfer_answer(transfer_id: str, request: Request):
    """Play the whisper to the destination and gather an accept/decline digit."""
    manager = await get_call_transfer_manager()
    transfer_context = await manager.get_transfer_context(transfer_id)
    if not transfer_context or not is_warm_context(transfer_context):
        return _twiml_response(twilio_hangup_twiml())

    if not await _verify_twilio_transfer_request(request, transfer_context):
        logger.warning(f"Invalid Twilio signature for warm transfer {transfer_id}")
        raise HTTPException(status_code=401, detail="Invalid webhook signature")

    form_data = dict(await request.form())
    call_sid = form_data.get("CallSid", "")
    if transfer_context.call_sid and not destination_leg_matches(
        transfer_context, call_sid
    ):
        logger.warning(f"Twilio warm answer CallSid mismatch for {transfer_id}")
        return _twiml_response(twilio_hangup_twiml())
    if call_sid and transfer_context.call_sid != call_sid:
        transfer_context.call_sid = call_sid
        await manager.store_transfer_context(transfer_context)

    backend_endpoint, _ = await get_backend_endpoints()
    action_url = (
        f"{backend_endpoint}/api/v1/telephony/twilio/warm-transfer/"
        f"{transfer_id}/confirm"
    )
    timeout_url = (
        f"{backend_endpoint}/api/v1/telephony/twilio/warm-transfer/"
        f"{transfer_id}/timeout"
    )
    whisper = transfer_context.whisper_message or (
        "Incoming transfer. Press 1 to accept the call, or press 2 to decline."
    )
    return _twiml_response(
        twilio_gather_twiml(
            whisper_message=whisper,
            action_url=action_url,
            timeout_url=timeout_url,
            confirmation_timeout=transfer_context.confirmation_timeout,
        )
    )


@router.post("/twilio/warm-transfer/{transfer_id}/confirm", include_in_schema=False)
async def handle_twilio_warm_transfer_confirm(transfer_id: str, request: Request):
    """Handle destination DTMF confirmation for a Twilio warm transfer."""
    manager = await get_call_transfer_manager()
    transfer_context = await manager.get_transfer_context(transfer_id)
    if not transfer_context or not is_warm_context(transfer_context):
        return _twiml_response(twilio_hangup_twiml())

    if not await _verify_twilio_transfer_request(request, transfer_context):
        logger.warning(f"Invalid Twilio signature for warm confirm {transfer_id}")
        raise HTTPException(status_code=401, detail="Invalid webhook signature")

    form_data = dict(await request.form())
    call_sid = form_data.get("CallSid", "") or transfer_context.call_sid
    if not destination_leg_matches(transfer_context, call_sid):
        logger.warning(f"Twilio warm confirm CallSid mismatch for {transfer_id}")
        return _twiml_response(twilio_hangup_twiml())
    outcome = classify_confirmation_digit(
        form_data.get("Digits"),
        accept_digit=transfer_context.accept_digit,
        decline_digit=transfer_context.decline_digit,
    )

    if outcome == "accepted":
        await publish_warm_accept(manager, transfer_context, call_sid or "")
        return _twiml_response(
            twilio_conference_twiml(transfer_context.conference_name)
        )

    if outcome == "invalid" and await manager.claim_transfer_step(
        transfer_id, "warm_invalid_retry"
    ):
        backend_endpoint, _ = await get_backend_endpoints()
        return _twiml_response(
            twilio_gather_twiml(
                whisper_message=transfer_context.whisper_message
                or "Incoming transfer. Press 1 to accept the call, or press 2 to decline.",
                action_url=(
                    f"{backend_endpoint}/api/v1/telephony/twilio/warm-transfer/"
                    f"{transfer_id}/confirm"
                ),
                timeout_url=(
                    f"{backend_endpoint}/api/v1/telephony/twilio/warm-transfer/"
                    f"{transfer_id}/timeout"
                ),
                confirmation_timeout=transfer_context.confirmation_timeout,
            )
        )

    reason = "declined" if outcome == "declined" else "unconfirmed_timeout"
    await publish_warm_failure(
        manager,
        transfer_context,
        transfer_id=transfer_id,
        call_sid=call_sid,
        reason=reason,
    )
    return _twiml_response(twilio_hangup_twiml())


@router.post("/twilio/warm-transfer/{transfer_id}/timeout", include_in_schema=False)
async def handle_twilio_warm_transfer_timeout(transfer_id: str, request: Request):
    """Treat missing DTMF confirmation as voicemail/unavailable and hang up."""
    manager = await get_call_transfer_manager()
    transfer_context = await manager.get_transfer_context(transfer_id)
    if not transfer_context or not is_warm_context(transfer_context):
        return _twiml_response(twilio_hangup_twiml())

    if not await _verify_twilio_transfer_request(request, transfer_context):
        logger.warning(f"Invalid Twilio signature for warm timeout {transfer_id}")
        raise HTTPException(status_code=401, detail="Invalid webhook signature")

    form_data = dict(await request.form())
    call_sid = form_data.get("CallSid", "") or transfer_context.call_sid
    if not destination_leg_matches(transfer_context, call_sid):
        logger.warning(f"Twilio warm timeout CallSid mismatch for {transfer_id}")
        return _twiml_response(twilio_hangup_twiml())
    await publish_warm_failure(
        manager,
        transfer_context,
        transfer_id=transfer_id,
        call_sid=call_sid,
        reason="unconfirmed_timeout",
    )
    return _twiml_response(twilio_hangup_twiml())



@router.post("/twiml", include_in_schema=False)
async def handle_twiml_webhook(
    workflow_id: int,
    workflow_run_id: int,
    organization_id: int,
    request: Request,
):
    """
    Handle initial webhook from telephony provider.
    Returns provider-specific response (e.g., TwiML for Twilio).
    """

    workflow_run = await db_client.get_workflow_run_by_id(workflow_run_id)
    provider = await get_telephony_provider_for_run(workflow_run, organization_id)
    callback_data = dict(await request.form())

    is_valid = await provider.verify_inbound_signature(
        str(request.url),
        callback_data,
        dict(request.headers),
    )
    if not is_valid:
        logger.warning(
            f"[run {workflow_run_id}] Invalid Twilio signature on answer webhook"
        )
        raise HTTPException(status_code=401, detail="Invalid webhook signature")

    response_content = await provider.get_webhook_response(
        workflow_id, organization_id, workflow_run_id
    )

    return HTMLResponse(content=response_content, media_type="application/xml")


@router.post("/twilio/status-callback/{workflow_run_id}")
async def handle_twilio_status_callback(
    workflow_run_id: int,
    request: Request,
):
    """Handle Twilio-specific status callbacks."""
    set_current_run_id(workflow_run_id)

    # Parse form data
    form_data = await request.form()
    callback_data = dict(form_data)

    logger.info(
        f"[run {workflow_run_id}] Received status callback: {json.dumps(callback_data)}"
    )

    # Get workflow run to find organization
    workflow_run = await db_client.get_workflow_run_by_id(workflow_run_id)
    if not workflow_run:
        logger.warning(f"Workflow run {workflow_run_id} not found for status callback")
        return {"status": "ignored", "reason": "workflow_run_not_found"}

    # Get workflow and provider
    workflow = await db_client.get_workflow_by_id(workflow_run.workflow_id)
    if not workflow:
        logger.warning(f"Workflow {workflow_run.workflow_id} not found")
        return {"status": "ignored", "reason": "workflow_not_found"}

    provider = await get_telephony_provider_for_run(
        workflow_run, workflow.organization_id
    )

    is_valid = await provider.verify_inbound_signature(
        str(request.url),
        callback_data,
        dict(request.headers),
    )
    if not is_valid:
        logger.warning(f"Invalid webhook signature for workflow run {workflow_run_id}")
        raise HTTPException(status_code=401, detail="Invalid webhook signature")

    # Parse the callback data into generic format
    parsed_data = provider.parse_status_callback(callback_data)

    # Create StatusCallbackRequest from parsed data
    status_update = StatusCallbackRequest(
        call_id=parsed_data["call_id"],
        status=parsed_data["status"],
        from_number=parsed_data.get("from_number"),
        to_number=parsed_data.get("to_number"),
        direction=parsed_data.get("direction"),
        duration=parsed_data.get("duration"),
        extra=parsed_data.get("extra", {}),
    )

    # Process the status update
    await _process_status_update(workflow_run_id, status_update)

    return {"status": "success"}
