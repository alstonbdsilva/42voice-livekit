"""ARQ tasks: lot expiries and cached-status sync.

arq.py already registers FUNCTIONS and CRON_JOBS, so add tasks to these lists,
not to arq.py. Also sends the trial emails (day 7, day 12, ended).
"""

from datetime import UTC, datetime, timedelta

from arq import cron
from loguru import logger

from api.db import db_client
from api.services.billing import emails
from api.services.billing.trial import sync_status

_PAGE = 500


def trial_email_kind(status: str, ends_at: datetime, now: datetime) -> str | None:
    left = ends_at - now
    if left <= timedelta(0):
        return "ended" if left > -timedelta(days=3) else None
    if status != "trialing":
        return None
    if left <= timedelta(days=2):
        return "day12"
    return "day7" if left <= timedelta(days=7) else None


async def send_trial_emails() -> int:
    """Each kind goes once per org (marker in send_trial_email). Never raises."""
    sent = 0
    try:
        now = datetime.now(UTC)
        rows = await db_client.list_trial_window_accounts(
            now - timedelta(days=3), now + timedelta(days=7)
        )
        for org_id, status, ends_at in rows:
            kind = trial_email_kind(status, ends_at, now)
            if kind:
                sent += await emails.send_trial_email(org_id, kind)
    except Exception:
        logger.exception("trial emails failed")
    return sent


async def prune_webhook_payloads() -> int:
    """Drop payloads of finished webhook events older than 90 days. Never raises."""
    try:
        return await db_client.prune_webhook_payloads(
            datetime.now(UTC) - timedelta(days=90)
        )
    except Exception:
        logger.exception("webhook payload prune failed")
        return 0


async def billing_housekeeping(ctx) -> dict:
    expired = await db_client.post_expiries()
    pruned = await prune_webhook_payloads()
    changed, after = 0, 0
    while True:
        page = await db_client.list_billing_account_statuses(after, _PAGE)
        for org_id, cached in page:
            try:
                changed += await sync_status(org_id, cached)
            except Exception:
                logger.exception(f"billing status sync failed for org {org_id}")
        if len(page) < _PAGE:
            break
        after = page[-1][0]
    trial_emails = await send_trial_emails()
    logger.info(
        f"billing housekeeping: {expired} lots expired, {changed} statuses synced, "
        f"{trial_emails} trial emails, {pruned} webhook payloads pruned"
    )
    return {"expired": expired, "status_changed": changed, "trial_emails": trial_emails,
            "webhooks_pruned": pruned}


FUNCTIONS: list = [billing_housekeeping]
CRON_JOBS: list = [cron(billing_housekeeping, minute={0, 15, 30, 45}, run_at_startup=False)]
