"""Super-admin commission routes (partner-design.md 6.2).

Every route needs `get_superuser`; every write adds an `admin_audit_log` row with
before/after. Errors are `{"detail": {"code", "message"}}`.
"""

from datetime import UTC, datetime
from typing import Any, Awaitable, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from loguru import logger

from api.db import db_client
from api.db.commission_client import CommissionError
from api.db.models import UserModel
from api.schemas.commission import (
    AdjustmentBody,
    CloseBody,
    FxRatesBody,
    ManualFeeBody,
    MarkPaidBody,
    OverrideBody,
    RelinkBody,
    TiersBody,
    TrialCapBody,
)
from api.services.accounts import DEFAULT_PARTNER_TRIAL_CAP_30D
from api.services.auth.depends import get_superuser
from api.services.commission import engine

router = APIRouter(prefix="/superuser", tags=["commission-admin"])

FX_KEY = "commission.fx_rates"

_STATEMENT_COLS = (
    "id", "partner_org_id", "period", "status", "tier_name", "revenue_gbp_minor",
    "package_rate_bps", "topup_rate_bps", "override_applied", "totals", "closed_at",
    "closed_by", "paid_at", "paid_by", "paid_reference", "paid_note",
)
_LINE_COLS = (
    "id", "kind", "category", "client_org_id", "payment_id", "period", "paid_at", "currency",
    "net_minor", "gbp_minor", "rate_bps", "commission_minor", "memo",
)


def _err(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


async def _run(coro: Awaitable[Any]) -> Any:
    try:
        return await coro
    except CommissionError as e:
        raise _err(e.status, e.code, e.message)


async def _audit(
    request: Request, user: UserModel, action: str, target_type: str, target_id: int,
    *, organization_id: Optional[int] = None, before: Any = None, after: Any = None,
    reason: Optional[str] = None,
) -> None:
    await db_client.write_admin_audit(
        actor_user_id=user.id,
        actor_role=getattr(user, "role", None),
        action=action,
        target_type=target_type,
        target_id=target_id,
        organization_id=organization_id,
        before=jsonable_encoder(before),
        after=jsonable_encoder(after),
        reason=reason,
        ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        request_id=request.headers.get("x-request-id"),
    )


def _statement(st) -> dict[str, Any]:
    return {c: getattr(st, c) for c in _STATEMENT_COLS}


def _line(row) -> dict[str, Any]:
    return {c: getattr(row, c) for c in _LINE_COLS}


# -------------------------------------------------------------------- tiers
@router.get("/commission/tiers")
async def get_tiers(_: UserModel = Depends(get_superuser)):
    return {"tiers": await db_client.get_commission_tiers()}


@router.put("/commission/tiers")
async def put_tiers(body: TiersBody, request: Request, user: UserModel = Depends(get_superuser)):
    tiers = [t.model_dump() for t in body.tiers]
    if not tiers or tiers[0]["min_gbp_minor"] != 0:
        raise _err(422, "invalid_tiers", "The first tier must start at 0")
    if any(a["min_gbp_minor"] >= b["min_gbp_minor"] for a, b in zip(tiers, tiers[1:])):
        raise _err(422, "invalid_tiers", "Tier thresholds must be strictly ascending")
    if len({t["name"].strip().lower() for t in tiers}) != len(tiers):
        raise _err(422, "invalid_tiers", "Tier names must be unique")
    before = await db_client.get_commission_tiers()
    await db_client.set_commission_tiers(tiers)
    await _audit(request, user, "commission.tiers_updated", "commission_setting", 0,
                 before={"tiers": before}, after={"tiers": tiers})
    return {"tiers": tiers}


# ----------------------------------------------------------------- fx rates
@router.get("/commission/fx-rates")
async def get_fx_rates(_: UserModel = Depends(get_superuser)):
    return {"rates": await db_client.get_billing_setting(FX_KEY) or {}}


@router.put("/commission/fx-rates")
async def put_fx_rates(body: FxRatesBody, request: Request, user: UserModel = Depends(get_superuser)):
    rates: dict[str, str] = {}
    for cur, rate in body.rates.items():
        cur = cur.strip().upper()
        if len(cur) != 3 or cur == "GBP" or rate <= 0:
            raise _err(422, "invalid_fx_rates", f"Bad currency or rate: {cur}")
        rates[cur] = str(rate)
    before = await db_client.get_billing_setting(FX_KEY) or {}
    await db_client.upsert_billing_setting(FX_KEY, rates)
    await _audit(request, user, "commission.fx_rates_updated", "commission_setting", 0,
                 before={"rates": before}, after={"rates": rates})
    return {"rates": rates}


# ---------------------------------------------------------------- trial cap
@router.get("/commission/trial-cap")
async def get_trial_cap(_: UserModel = Depends(get_superuser)):
    return {"value": await db_client.get_partner_trial_cap(DEFAULT_PARTNER_TRIAL_CAP_30D)}


@router.put("/commission/trial-cap")
async def put_trial_cap(body: TrialCapBody, request: Request, user: UserModel = Depends(get_superuser)):
    before = await db_client.get_partner_trial_cap(DEFAULT_PARTNER_TRIAL_CAP_30D)
    await db_client.set_partner_trial_cap(body.value)
    await _audit(request, user, "commission.trial_cap_updated", "commission_setting", 0,
                 before={"value": before}, after={"value": body.value})
    return {"value": body.value}


# ---------------------------------------------------------------- overrides
@router.get("/commission/partners/{partner_org_id}/override")
async def get_override(partner_org_id: int, _: UserModel = Depends(get_superuser)):
    out = await db_client.get_partner_commission_override(partner_org_id)
    if out is None:
        raise _err(404, "partner_not_found", "Partner organization not found")
    return out


@router.put("/commission/partners/{partner_org_id}/override")
async def put_override(
    partner_org_id: int, body: OverrideBody, request: Request,
    user: UserModel = Depends(get_superuser),
):
    if "rate_bps" in body.model_fields_set:
        package = topup = body.rate_bps
    else:
        package, topup = body.package_bps, body.topup_bps
    res = await db_client.set_partner_commission_override(partner_org_id, package, topup)
    if res is None:
        raise _err(404, "partner_not_found", "Partner organization not found")
    before, after = res
    await _audit(request, user, "commission.override_updated", "organization", partner_org_id,
                 organization_id=partner_org_id, before=before, after=after)
    return after


# --------------------------------------------------------------- statements
@router.get("/commission/statements")
async def list_statements(
    period: Optional[str] = None, status: Optional[str] = None,
    partner_org_id: Optional[int] = None, _: UserModel = Depends(get_superuser),
):
    rows = await db_client.list_commission_statements(
        partner_org_id=partner_org_id, period=period, status=status
    )
    return {"statements": [_statement(r) for r in rows]}


@router.get("/commission/statements/preview")
async def preview_statement(
    partner_org_id: int, period: Optional[str] = None, _: UserModel = Depends(get_superuser)
):
    return jsonable_encoder(await _run(engine.preview(partner_org_id, period)))


@router.post("/commission/statements/close")
async def close_statements(body: CloseBody, request: Request, user: UserModel = Depends(get_superuser)):
    before_ids = {s.id for s in await db_client.list_commission_statements(period=body.period)}
    if body.partner_org_id is not None:
        st = await _run(engine.close(body.partner_org_id, body.period, user.id))
        results = [{"partner_org_id": body.partner_org_id,
                    "statement_id": st.id if st else None, "error": None}]
    else:
        results = await _run(engine.close_all(body.period, user.id))
    for st in await db_client.list_commission_statements(period=body.period):
        if st.id not in before_ids:
            await _audit(request, user, "commission.statement_closed", "commission_statement", st.id,
                         organization_id=st.partner_org_id, after=_statement(st))
    return {"period": body.period, "results": results}


@router.get("/commission/statements/{statement_id}")
async def get_statement(statement_id: int, _: UserModel = Depends(get_superuser)):
    st = await db_client.get_commission_statement(statement_id)
    if st is None:
        raise _err(404, "statement_not_found", "Statement not found")
    lines = await db_client.list_commission_statement_lines(statement_id)
    return {**_statement(st), "tiers": st.tiers, "fx_rates": st.fx_rates,
            "lines": [_line(r) for r in lines]}


@router.post("/commission/statements/{statement_id}/mark-paid")
async def mark_paid(
    statement_id: int, body: MarkPaidBody, request: Request, user: UserModel = Depends(get_superuser)
):
    before = await db_client.get_commission_statement(statement_id)
    if before is None:
        raise _err(404, "statement_not_found", "Statement not found")
    before_d = _statement(before)
    st = await _run(engine.mark_paid(
        statement_id, user.id, body.paid_reference, body.paid_note, body.paid_at
    ))
    if before_d["status"] != "paid":
        await _audit(request, user, "commission.statement_paid", "commission_statement", st.id,
                     organization_id=st.partner_org_id, before=before_d, after=_statement(st))
    return _statement(st)


# ------------------------------------------------------ manual fees, adjust
@router.post("/commission/manual-fees")
async def create_manual_fee(body: ManualFeeBody, request: Request, user: UserModel = Depends(get_superuser)):
    payment, created = await _run(db_client.create_manual_fee(
        client_org_id=body.client_org_id, amount_minor=body.amount_minor,
        tax_minor=body.tax_minor, currency=body.currency,
        paid_at=body.paid_at or datetime.now(UTC), description=body.description,
        idempotency_key=body.idempotency_key,
    ))
    if created:
        await _audit(request, user, "commission.manual_fee_created", "payment", 0,
                     organization_id=body.client_org_id, after=payment, reason=body.description)
        link = await db_client.get_client_partner_link(body.client_org_id)
        if link and link["partner_org_id"]:
            try:
                await engine.accrue(link["partner_org_id"])
            except Exception:  # the hourly sweep picks it up
                logger.exception("commission sweep after manual fee failed")
    return {**payment, "created": created}


@router.post("/commission/adjustments")
async def create_adjustment(body: AdjustmentBody, request: Request, user: UserModel = Depends(get_superuser)):
    row = await _run(db_client.add_commission_adjustment(
        partner_org_id=body.partner_org_id, currency=body.currency,
        amount_minor=body.amount_minor, category=body.category, reason=body.reason,
        period=engine.period_of(datetime.now(UTC)),
    ))
    await _audit(request, user, "commission.adjustment_created", "commission_accrual", row["id"],
                 organization_id=body.partner_org_id, after=row, reason=body.reason)
    return row


# ---------------------------------------------------------------- re-parent
@router.put("/organizations/{org_id}/partner")
async def relink_client(
    org_id: int, body: RelinkBody, request: Request, user: UserModel = Depends(get_superuser)
):
    current = await db_client.get_client_partner_link(org_id)
    if current is None:
        raise _err(404, "client_org_not_found", "Client organization not found")
    if current["partner_org_id"] is not None and current["partner_org_id"] != body.partner_org_id:
        await engine.accrue(current["partner_org_id"])  # 5.2: sweep the old partner first
    before, after = await _run(db_client.relink_client_org(org_id, body.partner_org_id))
    await _audit(request, user, "commission.client_relinked", "organization", org_id,
                 organization_id=org_id, before=before, after=after, reason=body.reason)
    return after
