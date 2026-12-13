"""Process one stored provider webhook event (billing-design.md 4, stages 4-5).

Normalize first (the adapter may call the gateway; no DB transaction is open),
then apply everything in one DB transaction. Raises on failure; the ARQ task
owns retries. Also used by the super-admin "retry" action.
"""

from functools import partial

from loguru import logger

from api.db import db_client
from api.services.billing import emails, geo
from api.services.billing.providers.base import RawEvent, get_provider
from api.tasks.commission import enqueue_commission_sweep


async def process_webhook_event(event_row_id: int) -> str:
    """Returns "processed" | "ignored" | "busy" | "missing"."""
    row = await db_client.get_webhook_event(event_row_id)
    if row is None:
        return "missing"
    if row.status in ("processed", "ignored"):
        return row.status
    provider = get_provider(row.provider)
    if provider is None:
        raise RuntimeError(f"billing provider {row.provider!r} is not configured")
    events = []
    if row.livemode == provider.livemode:  # else apply() marks it ignored
        events = await provider.normalize(
            RawEvent(
                provider=row.provider,
                event_id=row.event_id,
                livemode=row.livemode,
                type=row.type,
                occurred_at=row.occurred_at,
                payload=row.payload or {},
            )
        )
    regions = await db_client.get_billing_setting("billing.regions") or geo.DEFAULT_REGIONS
    status = await db_client.apply_billing_webhook_event(
        event_row_id,
        events,
        provider_livemode=provider.livemode,
        card_currency=partial(geo.currency_for_country, regions=regions),
    )
    if status == "processed":
        await _notify(events)  # after the commit; never fails the job
        await enqueue_commission_sweep(events)  # never raises
    return status


async def _notify(events) -> None:
    for ev in events:
        try:
            if ev.type in ("subscription.past_due", "subscription.canceled"):
                sub = await db_client.get_subscription_by_provider_id(ev.provider_subscription_id)
                if sub is None:
                    continue
                if ev.type == "subscription.past_due":
                    await emails.send_dunning(sub.organization_id, ev.attempt)
                else:
                    await emails.send_subscription_canceled(sub.organization_id)
            elif ev.type == "payment.action_required":
                p = await db_client.get_payment_unscoped(ev.order_id) if ev.order_id else None
                # auto top-up already emailed from the charge call
                if p is not None and p.kind != "auto_topup":
                    await emails.send_action_required(p.organization_id, ev.action_url or p.invoice_url)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"billing email for {ev.type} failed: {e}")
