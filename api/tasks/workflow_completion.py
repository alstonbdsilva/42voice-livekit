from arq import Retry
from loguru import logger
from pipecat.utils.run_context import set_current_run_id

from api.services.inbound_call_report import send_inbound_call_report
from api.services.plans.wallet import deduct_completed_run
from api.services.telephony.external_pbx_writeback import (
    sync_external_pbx_call_record,
)
from api.services.workflow_run_billing import (
    report_completed_workflow_run_platform_usage,
)
from api.tasks.run_integrations import run_integrations_post_workflow_run


# Backoff min(30*2**try, 1800)s over 12 tries covers ~4h of settle outages.
WORKFLOW_COMPLETION_MAX_TRIES = 12


async def _org_id_for_log(workflow_run_id: int):
    try:
        from api.db import db_client

        run = await db_client.get_workflow_run_by_id(workflow_run_id)
        return getattr(getattr(run, "workflow", None), "organization_id", None)
    except Exception:  # noqa: BLE001 - logging aid only
        return None


async def process_workflow_completion(
    _ctx,
    workflow_run_id: int,
):
    """Process workflow completion: run integrations and report billing.

    Recording/transcript uploads happen in the pipeline process itself
    (api/services/workflow_run_artifacts.py) before this job is enqueued,
    so this task needs no shared filesystem with the web tier.

    Args:
        _ctx: ARQ context (unused)
        workflow_run_id: The workflow run ID
    """
    run_id = str(workflow_run_id)
    set_current_run_id(run_id)

    logger.info(f"Processing workflow completion for run {workflow_run_id}")

    # Settle first and alone: if it fails we retry the whole job before any
    # non-idempotent step (integrations, emails, PBX write-back) has run. Settle
    # itself is idempotent per run. Old path (flag off) never raises.
    job_try = _ctx.get("job_try", 1) if isinstance(_ctx, dict) else 1
    try:
        await deduct_completed_run(workflow_run_id)
    except Exception as e:
        if job_try >= WORKFLOW_COMPLETION_MAX_TRIES:
            org_id = await _org_id_for_log(workflow_run_id)
            logger.error(
                f"billing settle permanently failed for run {workflow_run_id} "
                f"org {org_id}: {e}; continuing with non-billing work"
            )
        else:
            logger.error(f"Settle failed for run {workflow_run_id}, retrying: {e}")
            raise Retry(defer=min(30 * 2**job_try, 1800))

    # Run integrations including QA analysis (after uploads are complete)
    try:
        await run_integrations_post_workflow_run(_ctx, workflow_run_id)
    except Exception as e:
        logger.error(f"Error running integrations for workflow {workflow_run_id}: {e}")

    # Notify MPS after completion. MPS owns credit accounting.
    try:
        await report_completed_workflow_run_platform_usage(workflow_run_id)
    except Exception as e:
        logger.error(
            f"Error reporting platform usage for workflow {workflow_run_id}: {e}"
        )

    # Deliberately last. The write-back reads the run's gathered context to
    # resolve the workflow's mapped lead fields, and on an abrupt hangup the
    # final variable extraction can still be in flight when this job starts --
    # it is an LLM call on a dead socket. The steps above are themselves slow
    # (QA is another LLM round-trip), so running after them gives that
    # extraction time to land instead of writing the lead without it. No-ops
    # for runs that never had a PBX leg.
    try:
        await sync_external_pbx_call_record(workflow_run_id)
    except Exception as e:
        logger.error(
            f"Error writing back to external PBX for workflow {workflow_run_id}: {e}"
        )

    # Email the post-call report (inbound, or outbound if the agent asks for it)
    try:
        await send_inbound_call_report(workflow_run_id)
    except Exception as e:
        logger.error(
            f"Error sending call report email for workflow {workflow_run_id}: {e}",
            exc_info=True,
        )

    logger.info(f"Completed workflow completion processing for run {workflow_run_id}")
