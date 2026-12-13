"""Super-admin billing operations (billing slice 14), design section 6.2.

Every route needs `get_superuser`; every write adds an `admin_audit_log` row.
"""

from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field

from api.db import db_client
from api.db.models import UserModel
from api.db.platform_client import platform_client
from api.services.auth.depends import get_superuser
from api.services.billing import trial as trial_mod
from api.services.billing.events import process_webhook_event
from api.services.billing.flags import KEY as FLAGS_KEY
from api.services.billing.flags import invalidate_flags_cache

router = APIRouter(prefix="/billing/admin", tags=["billing-admin"])

REGIONS_KEY = "billing.regions"
FX_KEY = "billing.fx_rates"


# ------------------------------------------------------------------ helpers
async def _audit(
    request: Request,
    user: UserModel,
    action: str,
    target_type: str,
    target_id: int,
    *,
    organization_id: Optional[int] = None,
    before: Any = None,
    after: Any = None,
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


def _row(obj, *cols: str) -> dict[str, Any]:
    return {c: getattr(obj, c) for c in cols}


def _err(status: int, code: str, **extra) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, **extra})


# ----------------------------------------------------------------- settings
class SettingsBody(BaseModel):
    trial: Optional[dict] = None
    regions: Optional[dict[str, list[str]]] = None
    flags: Optional[dict[str, bool]] = None
    # Fixed USD-per-unit rates for the finance dashboard's USD total (no live FX).
    fx_rates: Optional[dict[str, float]] = None


async def _read_settings() -> dict[str, Any]:
    return {
        "trial": await trial_mod.get_trial_config(),
        "regions": await db_client.get_billing_setting(REGIONS_KEY),
        "flags": await platform_client.get_platform_config_value(FLAGS_KEY) or {},
        "fx_rates": await db_client.get_billing_setting(FX_KEY) or {},
    }


@router.get("/settings")
async def get_settings(_: UserModel = Depends(get_superuser)):
    return await _read_settings()


@router.put("/settings")
async def put_settings(
    body: SettingsBody, request: Request, user: UserModel = Depends(get_superuser)
):
    before = await _read_settings()
    if body.trial is not None:
        unknown = set(body.trial) - set(trial_mod.DEFAULT_TRIAL)
        if unknown:
            raise _err(422, "unknown_trial_keys", keys=sorted(unknown))
        await platform_client.upsert_platform_config(
            trial_mod.TRIAL_KEY, {**before["trial"], **body.trial}
        )
    if body.regions is not None:
        regions = {}
        for cur, countries in body.regions.items():
            if len(cur) != 3 or any(len(c) != 2 for c in countries):
                raise _err(422, "invalid_regions")
            regions[cur.upper()] = [c.upper() for c in countries]
        await db_client.upsert_billing_setting(REGIONS_KEY, regions)
    if body.fx_rates is not None:
        fx = {}
        for cur, rate in body.fx_rates.items():
            cur = cur.strip().upper()
            if len(cur) != 3 or not cur.isalpha() or cur == "USD" or not 0 < rate < 1_000_000:
                raise _err(422, "invalid_fx_rates")
            fx[cur] = float(rate)
        await db_client.upsert_billing_setting(FX_KEY, fx)
    if body.flags is not None:
        if set(body.flags) - {"ledger_reads", "read_only_enforced"}:
            raise _err(422, "unknown_flags")
        await platform_client.upsert_platform_config(
            FLAGS_KEY, {**before["flags"], **body.flags}
        )
        invalidate_flags_cache()
    after = await _read_settings()
    await _audit(
        request, user, "billing.settings_updated", "billing_setting", 0,
        before=before, after=after,
    )
    return after


# -------------------------------------------------------------------- plans
class PriceIn(BaseModel):
    currency: str = Field(min_length=3, max_length=3)
    amount_minor: int = Field(ge=0)


class PlanIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: Optional[str] = Field(None, max_length=512)
    minutes: int = Field(gt=0)
    validity_days: int = Field(30, gt=0)
    kind: Literal["pack", "subscription"] = "pack"
    interval: Literal["one_time", "month", "year"] = "one_time"
    is_active: bool = True
    sort_order: int = 0
    prices: list[PriceIn] = []


def _check_kind(kind: str, interval: str) -> None:
    if (kind == "pack") != (interval == "one_time"):
        raise _err(422, "invalid_kind_interval")


async def _plan_view(plan_id: int) -> dict[str, Any]:
    view = await db_client.get_plan_with_prices(plan_id)
    if view is None:
        raise _err(404, "plan_not_found")
    return view


@router.post("/plans", status_code=201)
async def create_plan(
    body: PlanIn, request: Request, user: UserModel = Depends(get_superuser)
):
    _check_kind(body.kind, body.interval)
    usd = next((p.amount_minor for p in body.prices if p.currency.upper() == "USD"), 0)
    plan_id = await db_client.create_plan_row(
        {**body.model_dump(exclude={"prices"}), "price_usd_cents": usd,
         "created_by_user_id": user.id}
    )
    try:
        await db_client.set_plan_prices(plan_id, [p.model_dump() for p in body.prices])
    except ValueError as e:
        raise _err(422, "invalid_price", message=str(e))
    view = await _plan_view(plan_id)
    await _audit(request, user, "billing.plan_created", "plan", plan_id, after=view)
    return view


@router.put("/plans/{plan_id}")
async def update_plan(
    plan_id: int,
    body: PlanIn,
    request: Request,
    user: UserModel = Depends(get_superuser),
):
    _check_kind(body.kind, body.interval)
    before = await _plan_view(plan_id)
    usd = next((p.amount_minor for p in body.prices if p.currency.upper() == "USD"), None)
    fields = body.model_dump(exclude={"prices"})
    if usd is not None:
        fields["price_usd_cents"] = usd
    await db_client.update_plan_row(plan_id, fields)
    try:
        await db_client.set_plan_prices(plan_id, [p.model_dump() for p in body.prices])
    except ValueError as e:
        raise _err(422, "invalid_price", message=str(e))
    view = await _plan_view(plan_id)
    await _audit(request, user, "billing.plan_updated", "plan", plan_id, before=before, after=view)
    return view


@router.get("/plans")
async def list_plans(_: UserModel = Depends(get_superuser)):
    return [await _plan_view(i) for i in await db_client.list_plan_ids()]


# ------------------------------------------------------------------- cutover
@router.post("/cutover/start-ledger")
async def start_ledger(request: Request, user: UserModel = Depends(get_superuser)):
    result = await db_client.start_ledger_at_zero()
    await _audit(request, user, "billing.ledger_started", "billing_setting", 0, after=result)
    return result


@router.get("/invariants")
async def invariants(_: UserModel = Depends(get_superuser)):
    result = await db_client.check_ledger_invariants()
    return {"clean": not any(result.values()), "checks": result}


# ---------------------------------------------------------------- org tools
@router.get("/orgs/{org_id}")
async def org_view(org_id: int, _: UserModel = Depends(get_superuser)):
    account = await db_client.get_billing_account(org_id)
    if account is None:
        raise _err(404, "no_billing_account")
    lots = await db_client.list_org_grants(org_id)
    sub = await db_client.get_latest_subscription(org_id)
    return {
        "account": _row(account, "country", "currency", "entity", "status", "trial_ends_at",
                        "trial_denied_reason", "bound_at", "ledger_since"),
        "state": await db_client.get_billing_state(org_id),
        "lots": [
            _row(g, "id", "amount", "remaining", "source", "expires_at", "revoked_at")
            for g in lots
        ],
        "ledger": (await db_client.list_ledger_entries(org_id, limit=50))["entries"],
        "payments": [
            _row(p, "id", "kind", "status", "amount_minor", "currency", "refunded_minor",
                 "created_at")
            for p in await db_client.list_payments(org_id, limit=50)
        ],
        "subscription": _row(sub, "id", "status", "current_period_end") if sub else None,
    }


class AdjustBody(BaseModel):
    minutes: float  # negative = clawback
    expires_at: Optional[datetime] = None
    reason: str = Field(min_length=3)
    idempotency_key: str = Field(min_length=8, max_length=64)


@router.post("/orgs/{org_id}/adjust")
async def adjust(
    org_id: int,
    body: AdjustBody,
    request: Request,
    user: UserModel = Depends(get_superuser),
):
    """Positive minutes grant a lot; negative minutes claw back from live lots (earliest expiry first)."""
    if await db_client.get_billing_account(org_id) is None:
        raise _err(404, "no_billing_account")
    if body.minutes == 0:
        raise _err(422, "minutes_required")
    key = f"admin:{org_id}:{body.idempotency_key}"
    if body.minutes < 0:
        res = await db_client.clawback_minutes(
            org_id, -body.minutes, key, actor_user_id=user.id, memo=body.reason
        )
        if res["insufficient"]:
            raise _err(409, "insufficient_minutes", available=float(res["available"]))
        if res["applied"]:
            await _audit(
                request, user, "billing.minutes_clawed_back", "org", org_id,
                organization_id=org_id, after={"minutes": body.minutes, "txn_id": res["txn_id"]},
                reason=body.reason,
            )
        return {"applied": res["applied"], "txn_id": res["txn_id"], "grant_id": None}
    res = await db_client.grant_minutes(
        org_id, body.minutes, "admin", key,
        body.expires_at, actor_user_id=user.id, memo=body.reason,
    )
    if res["applied"]:
        await _audit(
            request, user, "billing.minutes_granted", "org", org_id,
            organization_id=org_id, after={"minutes": body.minutes, "grant_id": res["grant_id"]},
            reason=body.reason,
        )
    return res


class ExtendTrialBody(BaseModel):
    days: Optional[int] = Field(None, gt=0)
    minutes: Optional[float] = Field(None, gt=0)
    reason: str = Field(min_length=3)
    idempotency_key: str = Field(min_length=8, max_length=64)


@router.post("/orgs/{org_id}/extend-trial")
async def extend_trial(
    org_id: int,
    body: ExtendTrialBody,
    request: Request,
    user: UserModel = Depends(get_superuser),
):
    account = await db_client.get_billing_account(org_id)
    if account is None:
        raise _err(404, "no_billing_account")
    cfg = await trial_mod.get_trial_config()
    days, minutes = body.days or cfg["days"], body.minutes or cfg["minutes"]
    base = max(account.trial_ends_at or datetime.now(UTC), datetime.now(UTC))
    ends_at = base + timedelta(days=days)
    res = await db_client.grant_minutes(
        org_id, minutes, "trial", f"admin:{org_id}:{body.idempotency_key}", ends_at,
        actor_user_id=user.id, memo=f"Trial extended: {body.reason}",
    )
    if res["applied"]:
        await db_client.update_billing_account(
            org_id, trial_ends_at=ends_at, trial_denied_reason=None
        )
        await trial_mod.sync_status(org_id)
        await _audit(
            request, user, "billing.trial_extended", "org", org_id, organization_id=org_id,
            before={"trial_ends_at": account.trial_ends_at},
            after={"trial_ends_at": ends_at, "minutes": minutes}, reason=body.reason,
        )
    return {**res, "trial_ends_at": ends_at}


# ------------------------------------------------------------- webhook ops
@router.get("/webhook-events")
async def webhook_events(
    status: Optional[str] = "failed", limit: int = 100, _: UserModel = Depends(get_superuser)
):
    rows = await db_client.list_webhook_events(status, limit=max(1, min(limit, 500)))
    return [
        _row(r, "id", "provider", "event_id", "type", "status", "attempts", "last_error",
             "received_at")
        for r in rows
    ]


@router.post("/webhook-events/{event_id}/retry")
async def retry_webhook_event(
    event_id: int, request: Request, user: UserModel = Depends(get_superuser)
):
    try:
        outcome = await process_webhook_event(event_id)
    except Exception as e:
        outcome = f"error: {e}"
    if outcome == "missing":
        raise _err(404, "event_not_found")
    await _audit(
        request, user, "billing.webhook_retried", "webhook_event", event_id, after={"outcome": outcome}
    )
    return {"outcome": outcome}


@router.get("/payments")
async def payments_needing_attention(
    status: Literal["failed", "needs_review"] = "needs_review",
    limit: int = 100,
    _: UserModel = Depends(get_superuser),
):
    rows = await db_client.list_payments_by_status(status, max(1, min(limit, 500)))
    return [
        _row(p, "id", "organization_id", "provider", "kind", "status", "failure_code",
             "amount_minor", "currency", "created_at")
        for p in rows
    ]


class ClearReviewBody(BaseModel):
    status: Literal["succeeded", "failed"]
    reason: str = Field(min_length=3)


@router.post("/payments/{payment_id}/clear-review")
async def clear_review(
    payment_id: str,
    body: ClearReviewBody,
    request: Request,
    user: UserModel = Depends(get_superuser),
):
    try:
        p = await db_client.get_payment_unscoped(payment_id)
    except Exception:
        p = None
    if p is None:
        raise _err(404, "payment_not_found")
    if p.status != "needs_review":
        raise _err(409, "not_needs_review")
    if body.status == "succeeded":
        if await db_client.settle_needs_review_payment(str(p.id)) is None:
            raise _err(409, "not_needs_review")
    else:
        await db_client.update_payment(p.organization_id, p.id, status=body.status, failure_code=None)
    await _audit(
        request, user, "billing.review_cleared", "org", p.organization_id,
        organization_id=p.organization_id,
        before={"payment_id": str(p.id), "status": "needs_review"},
        after={"payment_id": str(p.id), "status": body.status}, reason=body.reason,
    )
    return {"id": str(p.id), "status": body.status}
