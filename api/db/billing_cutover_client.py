"""Zero-start cutover and ledger sanity checks (billing-design.md section 8, as
reduced by owner decision Q1: old purchases were sandbox tests and are wiped)."""

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert

from api.db.base_client import BaseDBClient
from api.db.models import BillingAccountModel, OrganizationModel, PlanPurchaseModel

LEGACY_STATUS = "legacy_test"  # plan_purchases.status; no old query matches it

_TOLERANCE = "0.001"
_CHECKS = {
    # B: every transaction sums to zero per unit
    "B": """SELECT txn_id::text AS ref FROM ledger_entries
            GROUP BY txn_id, unit HAVING ABS(SUM(amount)) > {tol}""",
    # C: every lot's wallet entries equal its remaining
    "C": """SELECT g.id::text AS ref FROM ledger_grants g
            LEFT JOIN ledger_entries e ON e.grant_id = g.id AND e.account = 'wallet'
            GROUP BY g.id, g.remaining
            HAVING ABS(COALESCE(SUM(e.amount), 0) - g.remaining) > {tol}""",
    # D: succeeded payment has exactly one grant; a grant's payment is succeeded
    "D": """SELECT p.id::text AS ref FROM payments p
            WHERE p.status = 'succeeded' AND p.kind <> 'setup'
              AND (SELECT COUNT(*) FROM ledger_grants g WHERE g.payment_id = p.id) <> 1
            UNION ALL
            SELECT g.id::text FROM ledger_grants g JOIN payments p ON p.id = g.payment_id
            WHERE p.status <> 'succeeded'""",
    # E: no hold stuck an hour past its expiry
    "E": """SELECT id::text AS ref FROM usage_reservations
            WHERE status = 'held' AND expires_at < :stuck_before""",
}


class BillingCutoverClient(BaseDBClient):
    async def start_ledger_at_zero(self) -> dict[str, int]:
        """Idempotent. Gives every org a billing account stamped `ledger_since`
        (no minutes granted) and marks old paid purchases as legacy test data.
        Rows are kept; nothing is deleted. Run it when `ledger_reads` is switched on."""
        now = datetime.now(UTC)
        async with self.async_session() as s:
            org_ids = (await s.execute(select(OrganizationModel.id))).scalars().all()
            if org_ids:
                await s.execute(
                    insert(BillingAccountModel)
                    .values([{"organization_id": i} for i in org_ids])
                    .on_conflict_do_nothing(index_elements=["organization_id"])
                )
            stamped = await s.execute(
                update(BillingAccountModel)
                .where(BillingAccountModel.ledger_since.is_(None))
                .values(ledger_since=now)
            )
            legacy = await s.execute(
                update(PlanPurchaseModel)
                .where(PlanPurchaseModel.status == "paid")
                .values(status=LEGACY_STATUS)
            )
            await s.commit()
        return {"accounts_stamped": stamped.rowcount, "purchases_marked_legacy": legacy.rowcount}

    async def check_ledger_invariants(self, now: datetime | None = None) -> dict[str, list[str]]:
        """Checks B-E of section 8.3 (A is moot with a zero start). Empty lists = clean."""
        params = {"stuck_before": (now or datetime.now(UTC)) - timedelta(hours=1)}
        out: dict[str, Any] = {}
        async with self.async_session() as s:
            for name, sql in _CHECKS.items():
                rows = await s.execute(text(sql.format(tol=_TOLERANCE)), params if name == "E" else {})
                out[name] = [r.ref for r in rows]
        return out
