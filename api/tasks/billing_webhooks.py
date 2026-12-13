"""ARQ task: apply stored provider webhook events, plus the retry sweep
(billing-design.md 4, stages 5-7).

Job ids are `bwh:{event_id}:{attempts}`: the sweep re-enqueues with the same
id, so a job that is still queued or deferred in Redis is never doubled; only
genuinely lost work is re-injected.
"""

from datetime import UTC, datetime, timedelta

from arq import cron
from arq.worker import func
from loguru import logger

from api.db import db_client
from api.services.billing.events import process_webhook_event
from api.tasks.function_names import FunctionNames

# Delay before retry n (after the n-th failed attempt). Attempt 5 failing -> failed.
# The design lists a 6 h step too, but also "failed after 5 attempts"; 5 attempts
# need only 4 delays, so the 6 h step is dropped (a super admin can retry).
RETRY_DELAYS = (30, 120, 600, 3600)
MAX_ATTEMPTS = len(RETRY_DELAYS) + 1
SWEEP_AFTER = timedelta(minutes=2)


async def enqueue_billing_webhook_event(event_id: int, attempts: int = 0, defer_by: int | None = None):
    from api.tasks.arq import enqueue_job  # lazy: arq.py imports this module

    kwargs = {"_job_id": f"bwh:{event_id}:{attempts}"}
    if defer_by:
        kwargs["_defer_by"] = defer_by
    return await enqueue_job(FunctionNames.PROCESS_BILLING_WEBHOOK_EVENT, event_id, **kwargs)


async def process_billing_webhook_event(ctx, event_id: int) -> str:
    try:
        return await process_webhook_event(event_id)
    except Exception as e:
        row = await db_client.get_webhook_event(event_id)
        attempts = (row.attempts if row else 0) + 1
        error = f"{type(e).__name__}: {e}"[:500]  # no payload or repr dumps
        if attempts >= MAX_ATTEMPTS:
            await db_client.mark_webhook_event(event_id, "failed", error)
            logger.error(f"billing webhook {event_id} failed after {attempts} attempts: {error}")
            return "failed"
        if not await db_client.mark_webhook_event(event_id, "pending", error):  # bumps attempts
            return "done"  # another worker finished it meanwhile
        await enqueue_billing_webhook_event(event_id, attempts, RETRY_DELAYS[attempts - 1])
        logger.warning(f"billing webhook {event_id} attempt {attempts} failed, retrying: {error}")
        return "retry"


async def sweep_billing_webhook_events(_ctx) -> int:
    """Re-enqueue events still pending 2 minutes after receipt (lost jobs)."""
    older_than = datetime.now(UTC) - SWEEP_AFTER
    total, page = 0, 200
    while True:
        rows = await db_client.list_webhook_events(
            "pending", older_than=older_than, limit=page, offset=total
        )
        for row in rows:
            await enqueue_billing_webhook_event(row.id, row.attempts)
        total += len(rows)
        if len(rows) < page:
            break
    if total:
        logger.info(f"billing webhook sweep: re-enqueued {total} pending events")
    return total


# keep_result=0: a finished job leaves no result key, so the sweep can re-enqueue
# the same job id at once (e.g. after a "busy" run) instead of an hour later.
FUNCTIONS: list = [func(process_billing_webhook_event, keep_result=0)]
CRON_JOBS: list = [
    cron(sweep_billing_webhook_events, minute=set(range(0, 60, 5)), second=15, run_at_startup=True)
]
