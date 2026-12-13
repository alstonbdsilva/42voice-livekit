"""ARQ task: nightly ledger sanity check (billing-design.md 8.3, zero-start).

Read-only. Logs an error per failing check (B-E); nothing is fixed automatically."""

from arq import cron
from loguru import logger

from api.db import db_client

async def reconcile_billing(ctx) -> dict[str, list[str]]:
    result = await db_client.check_ledger_invariants()
    for check, refs in result.items():
        if refs:
            logger.error("billing reconcile check {} failed for {} rows: {}", check, len(refs), refs[:20])
    return result


FUNCTIONS: list = [reconcile_billing]
CRON_JOBS: list = [cron(reconcile_billing, hour=3, minute=15, second=0)]
