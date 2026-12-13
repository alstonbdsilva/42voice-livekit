"""Commission engine SQL (partner-design.md 5): accrual sweep, close, mark-paid.

The math lives in `api/services/commission/engine.py` and is passed in as
`compute` (same callback pattern as `card_currency` in the webhook client), so
close runs in ONE transaction with the partner org row locked.
"""

from typing import Any, Callable, Optional

from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from api.db.base_client import BaseDBClient
from api.db.models import (
    CommissionAccrualModel,
    CommissionStatementModel,
    OrganizationModel,
    PaymentModel,
    PlanSettingModel,
)


class CommissionError(Exception):
    """A close/mark-paid precondition failed; routes map it to `status` + `code`."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


_PARTNER = "(CAST(:partner AS int) IS NULL OR {col} = CAST(:partner AS int))"

# 5.1 + 5.2 + D10 + D12. Zero-value rows (card-setup "payments") are skipped.
_EARN = f"""
INSERT INTO commission_accruals (partner_org_id, client_org_id, payment_id, kind, category,
    period, paid_at, currency, net_minor, idempotency_key)
SELECT o.partner_org_id, p.organization_id, p.id, 'earn',
    COALESCE(pl.commission_category,
             CASE WHEN p.kind IN ('pack', 'auto_topup') THEN 'topup' ELSE 'package' END),
    to_char(p.paid_at AT TIME ZONE 'UTC', 'YYYY-MM'), p.paid_at, p.currency,
    p.amount_minor, 'earn:' || p.id::text  -- amount_minor is already net of tax
FROM payments p
JOIN organizations o ON o.id = p.organization_id
LEFT JOIN plans pl ON pl.id = p.plan_id
WHERE o.partner_org_id IS NOT NULL AND {_PARTNER.format(col="o.partner_org_id")}
  AND p.status = 'succeeded'
  AND p.kind IN ('subscription_initial', 'subscription_renewal', 'setup', 'pack', 'auto_topup')
  AND (p.livemode OR CAST(:include_test AS boolean))
  AND p.paid_at >= o.partner_linked_at
  AND p.amount_minor > 0
ON CONFLICT (idempotency_key) DO NOTHING
"""

# 5.4: commission already on a statement, payment disputed/refunded/lost.
_CLAWBACK = f"""
INSERT INTO commission_accruals (partner_org_id, client_org_id, payment_id, kind, category,
    period, currency, net_minor, commission_minor, idempotency_key, memo)
SELECT a.partner_org_id, a.client_org_id, a.payment_id, 'clawback', a.category, :period,
    a.currency, 0, -a.commission_minor, 'clawback:' || p.id::text, 'payment ' || p.status
FROM commission_accruals a JOIN payments p ON p.id = a.payment_id
WHERE a.kind = 'earn' AND a.statement_id IS NOT NULL
  AND p.status IN ('needs_review', 'refunded', 'failed')
  AND {_PARTNER.format(col="a.partner_org_id")}
ON CONFLICT (idempotency_key) DO NOTHING
"""

# 5.4: dispute won (clear-review -> succeeded) after a clawback.
_REINSTATE = f"""
INSERT INTO commission_accruals (partner_org_id, client_org_id, payment_id, kind, category,
    period, currency, net_minor, commission_minor, idempotency_key, memo)
SELECT c.partner_org_id, c.client_org_id, c.payment_id, 'reinstate', c.category, :period,
    c.currency, 0, -c.commission_minor, 'reinstate:' || p.id::text, 'dispute won'
FROM commission_accruals c JOIN payments p ON p.id = c.payment_id
WHERE c.kind = 'clawback' AND p.status = 'succeeded'
  AND {_PARTNER.format(col="c.partner_org_id")}
ON CONFLICT (idempotency_key) DO NOTHING
"""

# 5.4: an unstatemented earn whose payment ended for good is never payable.
_VOID = f"""
UPDATE commission_accruals a SET voided_at = now()
FROM payments p
WHERE p.id = a.payment_id AND a.kind = 'earn' AND a.statement_id IS NULL
  AND a.voided_at IS NULL AND p.status IN ('refunded', 'failed')
  AND {_PARTNER.format(col="a.partner_org_id")}
"""


class CommissionClient(BaseDBClient):
    # ------------------------------------------------------------------ sweep
    async def _accrue(
        self, s: AsyncSession, partner_org_id: Optional[int], current_period: str, include_test: bool
    ) -> dict[str, int]:
        p = {"partner": partner_org_id}
        counts = {}
        for name, sql, extra in (
            ("earn", _EARN, {"include_test": include_test}),
            ("clawback", _CLAWBACK, {"period": current_period}),
            ("reinstate", _REINSTATE, {"period": current_period}),
            ("voided", _VOID, {}),
        ):
            counts[name] = (await s.execute(text(sql), {**p, **extra})).rowcount
        return counts

    async def accrue_commissions(
        self, partner_org_id: Optional[int], *, current_period: str, include_test: bool
    ) -> dict[str, int]:
        """Idempotent sweep (5.2, 5.4). Returns rows written per kind."""
        async with self.async_session() as s:
            counts = await self._accrue(s, partner_org_id, current_period, include_test)
            await s.commit()
            return counts

    async def payments_touch_partner_clients(
        self, order_ids: list[str], payment_refs: list[str], invoice_refs: list[str]
    ) -> bool:
        """True if any referenced payment belongs to a partner-linked org."""
        if not (order_ids or payment_refs or invoice_refs):
            return False
        async with self.async_session() as s:
            return bool(
                await s.scalar(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM organizations o "
                        "JOIN payments p ON p.organization_id = o.id "
                        "WHERE o.partner_org_id IS NOT NULL AND ("
                        "p.id::text = ANY(CAST(:o AS text[])) "
                        "OR p.provider_payment_id = ANY(CAST(:pp AS text[])) "
                        "OR p.provider_invoice_id = ANY(CAST(:pi AS text[]))))"
                    ),
                    {"o": order_ids, "pp": payment_refs, "pi": invoice_refs},
                )
            )

    # ------------------------------------------------------------ open lines
    async def _settings(self, s: AsyncSession) -> tuple[list, dict]:
        tiers = await s.get(PlanSettingModel, "commission.tiers")
        fx = await s.get(PlanSettingModel, "commission.fx_rates")
        return list(tiers.value if tiers else []), dict(fx.value if fx else {})

    async def _open_lines(self, s: AsyncSession, partner_org_id: int, period: str) -> list:
        """5.3 steps 2 and 6: unstatemented, un-voided rows up to `period`;
        an earn only while its payment is succeeded (or gone with its org)."""
        A = CommissionAccrualModel
        return list(
            (
                await s.execute(
                    select(A)
                    .outerjoin(PaymentModel, PaymentModel.id == A.payment_id)
                    .where(
                        A.partner_org_id == partner_org_id,
                        A.statement_id.is_(None),
                        A.voided_at.is_(None),
                        A.period <= period,
                        or_(A.kind != "earn", A.payment_id.is_(None), PaymentModel.status == "succeeded"),
                    )
                    .order_by(A.id)
                )
            ).scalars()
        )

    async def commission_preview_inputs(
        self, partner_org_id: int, period: str, *, current_period: str, include_test: bool
    ) -> Optional[dict[str, Any]]:
        """Sweep this partner, then return what close would read. None if no such org."""
        async with self.async_session() as s:
            org = await s.get(OrganizationModel, partner_org_id)
            if org is None:
                return None
            overrides = org.commission_package_bps_override, org.commission_topup_bps_override
            await self._accrue(s, partner_org_id, current_period, include_test)
            await s.commit()
            tiers, fx = await self._settings(s)
            return {
                "lines": await self._open_lines(s, partner_org_id, period),
                "tiers": tiers,
                "fx": fx,
                "package_override": overrides[0],
                "topup_override": overrides[1],
            }

    # ------------------------------------------------------------------ close
    async def close_commission_statement(
        self,
        partner_org_id: int,
        period: str,
        *,
        actor: Optional[int],
        current_period: str,
        include_test: bool,
        compute: Callable[..., dict],
    ) -> Optional[CommissionStatementModel]:
        """5.3 in one transaction. Existing statement -> returned as is.
        No rows -> None, nothing written. `compute` errors roll everything back."""
        S = CommissionStatementModel
        async with self.async_session() as s:
            org = (
                await s.execute(
                    select(OrganizationModel)
                    .where(OrganizationModel.id == partner_org_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if org is None:
                raise CommissionError(404, "partner_not_found", "Partner organization not found")
            existing = await s.scalar(select(S).where(S.partner_org_id == partner_org_id, S.period == period))
            if existing is not None:
                return existing
            latest = await s.scalar(select(func.max(S.period)).where(S.partner_org_id == partner_org_id))
            if latest is not None and latest > period:
                raise CommissionError(
                    409, "period_out_of_order", f"{latest} is already closed; periods close in order"
                )
            await self._accrue(s, partner_org_id, current_period, include_test)
            lines = await self._open_lines(s, partner_org_id, period)
            if not lines:
                await s.commit()  # keep the sweep
                return None
            tiers, fx = await self._settings(s)
            result = compute(
                lines, tiers, fx, org.commission_package_bps_override, org.commission_topup_bps_override
            )
            statement = S(
                partner_org_id=partner_org_id,
                period=period,
                status="closed",
                closed_by=actor,
                **{k: result[k] for k in (
                    "tier_name", "revenue_gbp_minor", "package_rate_bps", "topup_rate_bps",
                    "override_applied", "tiers", "fx_rates", "totals",
                )},
            )
            s.add(statement)
            await s.flush()
            by_id = {r["id"]: r for r in result["lines"]}
            for line in lines:
                line.statement_id = statement.id
                if line.kind == "earn":
                    r = by_id[line.id]
                    line.gbp_minor, line.rate_bps, line.commission_minor = (
                        r["gbp_minor"], r["rate_bps"], r["commission_minor"]
                    )
            await s.commit()
            await s.refresh(statement)
            return statement

    async def list_partners_with_open_commission(self, period: str) -> list[int]:
        """Partners with unstatemented rows up to `period` or payments not yet swept
        (callers sweep first). For "close all"."""
        A = CommissionAccrualModel
        async with self.async_session() as s:
            return list(
                (
                    await s.execute(
                        select(A.partner_org_id)
                        .where(A.statement_id.is_(None), A.voided_at.is_(None), A.period <= period)
                        .distinct()
                        .order_by(A.partner_org_id)
                    )
                ).scalars()
            )

    # ---------------------------------------------------------------- payout
    async def mark_commission_statement_paid(
        self,
        statement_id: int,
        *,
        actor: Optional[int],
        paid_reference: str,
        paid_note: Optional[str],
        paid_at,
        next_period: Callable[[str], str],
    ) -> Optional[CommissionStatementModel]:
        """5.5. Idempotent. A negative payable is carried into the next period
        as an `adjustment` (`carry:{statement_id}:{currency}`)."""
        async with self.async_session() as s:
            st = (
                await s.execute(
                    select(CommissionStatementModel)
                    .where(CommissionStatementModel.id == statement_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if st is None or st.status == "paid":
                return st
            st.status, st.paid_at, st.paid_by = "paid", paid_at, actor
            st.paid_reference, st.paid_note = paid_reference, paid_note
            for currency, t in (st.totals or {}).items():
                if t["payable"] < 0:
                    await s.execute(
                        text(
                            "INSERT INTO commission_accruals (partner_org_id, client_org_id, kind, "
                            "category, period, currency, net_minor, commission_minor, idempotency_key, memo) "
                            "VALUES (:p, :p, 'adjustment', 'package', :per, :c, 0, :amt, :k, :m) "
                            "ON CONFLICT (idempotency_key) DO NOTHING"
                        ),
                        {
                            "p": st.partner_org_id, "per": next_period(st.period), "c": currency,
                            "amt": t["payable"], "k": f"carry:{st.id}:{currency}",
                            "m": f"negative balance carried from statement {st.id} ({st.period})",
                        },
                    )
            await s.commit()
            await s.refresh(st)
            return st

    # ------------------------------------------------------------------ reads
    async def get_commission_statement(
        self, statement_id: int, partner_org_id: Optional[int] = None
    ) -> Optional[CommissionStatementModel]:
        """`partner_org_id` scopes the read for partner routes (foreign id -> None)."""
        S = CommissionStatementModel
        q = select(S).where(S.id == statement_id)
        if partner_org_id is not None:
            q = q.where(S.partner_org_id == partner_org_id)
        async with self.async_session() as s:
            return await s.scalar(q)

    async def list_commission_statements(
        self,
        partner_org_id: Optional[int] = None,
        period: Optional[str] = None,
        status: Optional[str] = None,
    ) -> list[CommissionStatementModel]:
        S = CommissionStatementModel
        q = select(S).order_by(S.period.desc(), S.partner_org_id)
        for col, v in ((S.partner_org_id, partner_org_id), (S.period, period), (S.status, status)):
            if v is not None:
                q = q.where(col == v)
        async with self.async_session() as s:
            return list((await s.execute(q)).scalars())

    async def list_commission_statement_lines(self, statement_id: int) -> list[CommissionAccrualModel]:
        A = CommissionAccrualModel
        async with self.async_session() as s:
            return list(
                (await s.execute(select(A).where(A.statement_id == statement_id).order_by(A.id))).scalars()
            )
