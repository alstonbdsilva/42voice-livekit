"""First consumers. Billing settlement and customer-webhook dispatch stay on
their existing synchronous paths in this phase (see plan, follow-ups)."""

from typing import Any

from loguru import logger

from api.events.consumer import Consumer
from api.services.posthog_client import POSTHOG_ORGANIZATION_GROUP_TYPE, capture_event


async def analytics_handler(env: dict[str, Any]) -> None:
    """Forward to PostHog; capture_event is a no-op when PostHog is not configured."""
    org_id = env.get("organization_id")
    data = env.get("data") or {}
    distinct_id = data.get("provider_id") or (f"org_{org_id}" if org_id else "system")
    capture_event(
        distinct_id=str(distinct_id),
        event=f"event.{env['type']}",
        properties={"event_id": env["id"], "organization_id": org_id, **data},
        groups={POSTHOG_ORGANIZATION_GROUP_TYPE: str(org_id)} if org_id else None,
    )


NOTIFY_TYPES = frozenset(
    {
        "trial.granted",
        "trial.expired",
        "payment.succeeded",
        "payment.failed",
        "subscription.renewed",
        "subscription.canceled",
    }
)


async def notify_handler(env: dict[str, Any]) -> None:
    """Scaffold. Trial and billing emails are still sent by the existing paths
    (billing/emails.py, tasks/billing_housekeeping.py); move them here later."""
    logger.debug(f"notify-consumer: {env['type']} org={env.get('organization_id')}")


CONSUMERS = [
    Consumer("analytics-consumer", analytics_handler),
    Consumer("notify-consumer", notify_handler, NOTIFY_TYPES),
]
