"""Gateway webhook receiver (billing-design.md 4, stages 1-3; 6.3).

No auth: the signature is the auth. Verify, store, enqueue, 200. Nothing slow
happens in the request; the ARQ job applies the event.
"""

from fastapi import APIRouter, Request
from loguru import logger

from api.db import db_client
from api.services.auth.session import auth_error
from api.services.billing.providers.base import InvalidSignature, UnknownProvider, get_provider
from api.tasks.billing_webhooks import enqueue_billing_webhook_event

MAX_BODY_BYTES = 1024 * 1024  # gateway events are a few KB

router = APIRouter(prefix="/billing/webhooks", tags=["billing-webhooks"])


@router.post("/{provider}")
async def receive_billing_webhook(provider: str, request: Request):
    try:
        adapter = get_provider(provider)
    except UnknownProvider:
        raise auth_error(404, "unknown_provider", "Unknown payment provider")
    if adapter is None:
        raise auth_error(503, "provider_not_configured", "Payment provider is not configured")
    too_big = auth_error(413, "payload_too_large", "Webhook body too large")
    try:
        if int(request.headers.get("content-length") or 0) > MAX_BODY_BYTES:
            raise too_big
    except ValueError:
        raise auth_error(400, "bad_request", "Invalid Content-Length")
    body = bytearray()
    async for chunk in request.stream():  # capped read: content-length can lie or be absent
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            raise too_big
    body = bytes(body)
    try:
        raw = adapter.verify_webhook(request.headers, body)
    except InvalidSignature:
        raise auth_error(400, "invalid_signature", "Invalid webhook signature")
    row_id = await db_client.insert_webhook_event_if_new(
        provider,
        raw.event_id,
        livemode=raw.livemode,
        type=raw.type,
        occurred_at=raw.occurred_at,
        payload=raw.payload,
    )
    if row_id is not None:
        try:
            await enqueue_billing_webhook_event(row_id)
        except Exception as e:  # stored already; the sweep picks it up
            logger.error(f"billing webhook {row_id}: enqueue failed, sweep will retry: {e!r}")
    return {"received": True}
