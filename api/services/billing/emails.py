"""Billing emails (billing-design.md slice 12). Plain text, sent to the org creator.

Every function returns False instead of raising: an email problem must never
fail a webhook job or an auto top-up. Call them after the DB commit.
"""

from typing import Optional

from loguru import logger

from api.constants import UI_APP_URL
from api.db import db_client
from api.services import email as email_service
from api.services.call_concurrency.rate_limiter import rate_limiter

LOW_BALANCE_MINUTES = 10
LOW_BALANCE_EVERY = 24 * 3600


def _billing_url() -> str:
    return f"{UI_APP_URL.rstrip('/')}/billing"


async def _recipient(org_id: int) -> Optional[str]:
    org = await db_client.get_organization_by_id(org_id)
    user_id = getattr(org, "created_by_user_id", None)
    user = await db_client.get_user_by_id(user_id) if user_id else None
    return getattr(user, "email", None)


async def _send(org_id: int, subject: str, body: str) -> bool:
    try:
        to = await _recipient(org_id)
        if not to:
            logger.warning(f"billing email {subject!r}: org {org_id} has no recipient")
            return False
        await email_service.send_email(to, subject, f"{body}\n\nThe 42Voice Team\n")
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning(f"billing email {subject!r} for org {org_id} failed: {e}")
        return False


async def send_action_required(org_id: int, action_url: Optional[str]) -> bool:
    return await _send(
        org_id,
        "Action needed: confirm your 42Voice payment",
        "Your bank needs you to confirm a payment before we can add your minutes.\n\n"
        f"Confirm it here: {action_url or _billing_url()}",
    )


async def send_dunning(org_id: int, attempt: Optional[int]) -> bool:
    n = f" (attempt {attempt})" if attempt else ""
    return await _send(
        org_id,
        "Your 42Voice subscription payment failed",
        f"We could not take your subscription payment{n}. We will try again; "
        f"to avoid losing access, update your payment method: {_billing_url()}",
    )


async def send_subscription_canceled(org_id: int) -> bool:
    return await _send(
        org_id,
        "Your 42Voice subscription was canceled",
        "Your subscription has ended. Minutes you already have stay usable until "
        f"they expire. You can pick a plan again any time: {_billing_url()}",
    )


async def send_low_balance(org_id: int, available) -> bool:
    """At most one per org per day."""
    if not await rate_limiter.acquire_token(
        0, 1, scope_key=f"billing:lowbal:{org_id}", window_seconds=LOW_BALANCE_EVERY
    ):
        return False
    return await _send(
        org_id,
        "Your 42Voice minutes are running low",
        f"You have about {float(available):.0f} minutes left. Top up to keep your agents running: "
        f"{_billing_url()}",
    )


TRIAL_EMAILS = {
    "day7": (
        "Your 42Voice trial: one week left",
        "You are halfway through your free trial. Pick a plan any time to keep your "
        "agents running after it ends: {url}",
    ),
    "day12": (
        "Your 42Voice trial ends in 2 days",
        "Your free trial ends in 2 days. Choose a plan now so your agents keep "
        "taking calls: {url}",
    ),
    "ended": (
        "Your 42Voice trial has ended",
        "Your free trial has ended. Choose a plan to start using your agents "
        "again: {url}",
    ),
}
TRIAL_EMAIL_ONCE = 90 * 24 * 3600


async def send_trial_email(org_id: int, kind: str) -> bool:
    """kind: day7 | day12 | ended. At most once per org and kind (Redis marker,
    taken before sending, so a failed send is not retried)."""
    if not await rate_limiter.acquire_token(
        0, 1, scope_key=f"billing:trialmail:{kind}:{org_id}", window_seconds=TRIAL_EMAIL_ONCE
    ):
        return False
    subject, body = TRIAL_EMAILS[kind]
    return await _send(org_id, subject, body.format(url=_billing_url()))
