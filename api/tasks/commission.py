"""ARQ: commission accrual sweep (partner-design.md 5.2).

Runs hourly, and once after every billing webhook that touched a payment of a
partner-linked org. The sweep is idempotent, so overlapping runs are safe.
"""

from arq import cron
from arq.worker import func
from loguru import logger

from api.db import db_client
from api.services.commission import engine
from api.tasks.function_names import FunctionNames


async def commission_sweep(_ctx) -> dict:
    try:
        return await engine.accrue()
    except Exception:
        logger.exception("commission sweep failed")
        return {}


async def enqueue_commission_sweep(events) -> None:
    """Called after the webhook commit. Never raises: commission must not fail the webhook job."""
    try:
        refs = [[getattr(e, a) for e in events if getattr(e, a, None)]
                for a in ("order_id", "provider_payment_id", "provider_invoice_id")]
        if not await db_client.payments_touch_partner_clients(*refs):
            return
        from api.tasks.arq import enqueue_job  # lazy: arq.py imports this module

        await enqueue_job(FunctionNames.COMMISSION_SWEEP)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"commission sweep enqueue failed: {e}")


# keep_result=0: a finished job leaves no result key behind.
FUNCTIONS: list = [func(commission_sweep, name=FunctionNames.COMMISSION_SWEEP, keep_result=0)]
CRON_JOBS: list = [cron(commission_sweep, minute=17, second=0)]
