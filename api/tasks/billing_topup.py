"""ARQ task: auto top-up check, enqueued after a run is settled (slice 12)."""

from arq.worker import func
from loguru import logger

from api.services.billing.topup import run_auto_topup as _run
from api.tasks.function_names import FunctionNames


async def enqueue_auto_topup(organization_id: int) -> None:
    """Never raises: a failed enqueue must not break call wrap-up.
    The job id dedupes a burst of settles into one queued check."""
    try:
        from api.tasks.arq import enqueue_job  # lazy: arq.py imports this module

        await enqueue_job(
            FunctionNames.RUN_AUTO_TOPUP, organization_id, _job_id=f"topup:{organization_id}"
        )
    except Exception as e:  # noqa: BLE001
        logger.warning(f"auto top-up enqueue failed for org {organization_id}: {e}")


async def run_auto_topup(ctx, organization_id: int) -> str:
    return await _run(organization_id)


# keep_result=0: a finished job leaves no key, so the next settle can enqueue again.
FUNCTIONS: list = [func(run_auto_topup, keep_result=0)]
CRON_JOBS: list = []
