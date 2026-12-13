"""Partner commission engine (partner-design.md 5, D7-D12).

Public API used by the cron/webhook task and the commission routes:
`accrue`, `preview`, `close`, `close_all`, `mark_paid`. Errors are
`CommissionError(status, code, message)`.
"""

import os
import re
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Optional

from api.db import db_client
from api.db.commission_client import CommissionError

__all__ = ["CommissionError", "accrue", "preview", "close", "close_all", "mark_paid", "compute"]

_PERIOD = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _include_test() -> bool:
    return os.getenv("COMMISSION_INCLUDE_TEST_PAYMENTS", "").lower() == "true"


def period_of(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m")


def next_period(period: str) -> str:
    y, m = map(int, period.split("-"))
    return f"{y + m // 12:04d}-{m % 12 + 1:02d}"


def _check_period(period: str) -> None:
    if not isinstance(period, str) or not _PERIOD.match(period):
        raise CommissionError(400, "invalid_period", "period must be YYYY-MM")


def _round(x: Decimal) -> int:
    return int(x.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def compute(lines, tiers, fx, package_override, topup_override, *, strict: bool = True) -> dict[str, Any]:
    """5.3 steps 3-6, pure. `lines` are accrual rows. strict=False (preview)
    leaves currencies without an FX rate out of tier revenue and lists them."""
    rates = {"GBP": Decimal(1), **{k.upper(): Decimal(str(v)) for k, v in fx.items()}}
    earns = [l for l in lines if l.kind == "earn"]
    missing = sorted({l.currency for l in earns} - rates.keys())
    if missing and strict:
        raise CommissionError(409, "fx_rate_missing", f"No FX rate to GBP for {', '.join(missing)}")
    gbp = {l.id: _round(l.net_minor * rates[l.currency]) for l in earns if l.currency in rates}
    revenue = sum(gbp.values())  # D7: whole month, both categories

    ordered = sorted(tiers, key=lambda t: t["min_gbp_minor"])
    tier = [t for t in ordered if t["min_gbp_minor"] <= revenue][-1]
    nxt = next((t for t in ordered if t["min_gbp_minor"] > revenue), None)
    bps = {
        "package": tier["package_bps"] if package_override is None else package_override,
        "topup": tier["topup_bps"] if topup_override is None else topup_override,
    }

    out, totals = [], {}
    for l in lines:
        t = totals.setdefault(l.currency, dict.fromkeys(
            ("package_net", "topup_net", "earned", "clawed_back", "reinstated", "adjustments", "payable"), 0
        ))
        if l.kind == "earn":
            rate = bps[l.category]
            amount = _round(Decimal(l.net_minor) * rate / 10000)
            t[f"{l.category}_net"] += l.net_minor
            t["earned"] += amount
        else:
            rate, amount = l.rate_bps, l.commission_minor or 0
            t[{"clawback": "clawed_back", "reinstate": "reinstated", "adjustment": "adjustments"}[l.kind]] += amount
        t["payable"] += amount
        out.append({
            "id": l.id, "kind": l.kind, "category": l.category, "client_org_id": l.client_org_id,
            "payment_id": str(l.payment_id) if l.payment_id else None, "period": l.period,
            "paid_at": l.paid_at.isoformat() if l.paid_at else None, "currency": l.currency,
            "net_minor": l.net_minor, "gbp_minor": gbp.get(l.id) if l.kind == "earn" else None,
            "rate_bps": rate, "commission_minor": amount, "memo": l.memo,
        })
    return {
        "tier_name": tier["name"],
        "revenue_gbp_minor": revenue,
        "package_rate_bps": bps["package"],
        "topup_rate_bps": bps["topup"],
        "override_applied": package_override is not None or topup_override is not None,
        "tiers": tiers,
        "fx_rates": fx,
        "totals": totals,
        "lines": out,
        "fx_missing": missing,
        "next_tier": nxt["name"] if nxt else None,
        "revenue_to_next_tier_gbp_minor": nxt["min_gbp_minor"] - revenue if nxt else None,
    }


async def accrue(partner_org_id: Optional[int] = None, *, now: Optional[datetime] = None) -> dict[str, int]:
    """Idempotent sweep: earn rows, clawbacks, reinstatements, voids."""
    return await db_client.accrue_commissions(
        partner_org_id, current_period=period_of(now or datetime.now(UTC)), include_test=_include_test()
    )


async def preview(
    partner_org_id: int, period: Optional[str] = None, *, now: Optional[datetime] = None
) -> dict[str, Any]:
    """What `close` would produce now (sweeps this partner first; writes no statement)."""
    current = period_of(now or datetime.now(UTC))
    period = period or current
    _check_period(period)
    data = await db_client.commission_preview_inputs(
        partner_org_id, period, current_period=current, include_test=_include_test()
    )
    if data is None:
        raise CommissionError(404, "partner_not_found", "Partner organization not found")
    result = compute(
        data["lines"], data["tiers"], data["fx"], data["package_override"], data["topup_override"],
        strict=False,
    )
    return {"partner_org_id": partner_org_id, "period": period, **result}


async def close(partner_org_id: int, period: str, actor: Optional[int], *, now: Optional[datetime] = None):
    """Close one month for one partner (5.3). Returns the statement (the existing
    one if already closed) or None when the month has no rows."""
    _check_period(period)
    current = period_of(now or datetime.now(UTC))
    if period >= current:
        raise CommissionError(409, "period_not_over", f"{period} is not over yet")
    return await db_client.close_commission_statement(
        partner_org_id, period, actor=actor, current_period=current,
        include_test=_include_test(), compute=compute,
    )


async def close_all(period: str, actor: Optional[int], *, now: Optional[datetime] = None) -> list[dict]:
    """Close `period` for every partner with open rows. One partner's error does not
    stop the others: [{partner_org_id, statement_id | None, error | None}]."""
    _check_period(period)
    await accrue(now=now)
    results = []
    for pid in await db_client.list_partners_with_open_commission(period):
        try:
            st = await close(pid, period, actor, now=now)
            results.append({"partner_org_id": pid, "statement_id": st.id if st else None, "error": None})
        except CommissionError as e:
            results.append({"partner_org_id": pid, "statement_id": None, "error": e.code})
    return results


async def mark_paid(
    statement_id: int,
    actor: Optional[int],
    paid_reference: str,
    paid_note: Optional[str] = None,
    paid_at: Optional[datetime] = None,
):
    """closed -> paid (5.5). Idempotent. 404 if the statement does not exist."""
    st = await db_client.mark_commission_statement_paid(
        statement_id, actor=actor, paid_reference=paid_reference, paid_note=paid_note,
        paid_at=paid_at or datetime.now(UTC), next_period=next_period,
    )
    if st is None:
        raise CommissionError(404, "statement_not_found", "Statement not found")
    return st
