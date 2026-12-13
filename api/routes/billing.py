"""Client billing routes: state, plans, profile (billing slice 6)."""

from fastapi import APIRouter, Depends, Request

from api.db import db_client
from api.db.models import UserModel
from api.schemas.billing import BillingProfileRequest
from api.services.auth.depends import get_user
from api.services.auth.session import auth_error
from api.services.billing import geo
from api.services.billing.access import require_billing_admin

router = APIRouter(prefix="/billing", tags=["billing"])


async def _regions() -> dict:
    return await db_client.get_billing_setting("billing.regions") or geo.DEFAULT_REGIONS


def _num(v) -> float:
    return float(v) if v is not None else 0.0


async def _state(request: Request, org_id: int) -> dict:
    await db_client.ensure_billing_account(org_id)
    account = await db_client.get_billing_account(org_id)
    ledger = await db_client.get_billing_state(org_id)
    region = geo.resolve_region(request, account, await _regions())
    sub = await db_client.get_live_subscription(org_id)
    grant = await db_client.get_trial_grant(org_id)
    status = ledger["status"]
    pending = await db_client.list_payments(org_id, statuses=["requires_action"], limit=1)
    action = pending[0] if pending else None
    pm = next(
        (
            m
            for m in await db_client.list_payment_methods(org_id)
            if m.id == account.default_payment_method_id
        ),
        None,
    )
    return {
        "status": status,
        "can_start_runs": ledger["available"] > 0,
        "can_write": status != "read_only",
        "minutes": {
            "available": _num(ledger["available"]),
            "reserved": _num(ledger["held"]),
            "next_expiry": ledger["next_expiry"],
        },
        "trial": {
            "active": status == "trialing",
            "ends_at": account.trial_ends_at,
            "minutes_total": _num(grant.minutes),
            "minutes_left": _num(ledger["available"]) if status == "trialing" else 0.0,
        }
        if grant
        else None,
        "trial_denied_reason": account.trial_denied_reason,
        "subscription": {
            "id": sub.id,
            "status": sub.status,
            "plan_id": sub.plan_id,
            "current_period_end": sub.current_period_end,
            "cancel_at_period_end": sub.cancel_at_period_end,
        }
        if sub
        else None,
        "country": region["country"],
        "detected_country": region["detected_country"],
        "currency": region["currency"],
        "country_locked": account.bound_at is not None,
        "provider": region["provider"],
        "default_payment_method": {
            "id": pm.id,
            "type": pm.type,
            "brand": pm.brand,
            "last4": pm.last4,
        }
        if pm
        else None,
        "auto_topup": {
            "supported": region["provider"] == "stripe",
            "enabled": account.auto_topup_enabled,
            "threshold_minutes": None
            if account.auto_topup_threshold_minutes is None
            else _num(account.auto_topup_threshold_minutes),
            "plan_price_id": account.auto_topup_plan_price_id,
            "monthly_cap": account.auto_topup_monthly_cap,
        },
        "action_url": action.invoice_url if action else None,
    }


@router.get("/state")
async def get_state(request: Request, user: UserModel = Depends(get_user)):
    return await _state(request, user.selected_organization_id)


@router.get("/plans")
async def get_plans(request: Request, user: UserModel = Depends(get_user)):
    account = await db_client.get_billing_account(user.selected_organization_id)
    region = geo.resolve_region(request, account, await _regions())
    pairs = await db_client.list_active_plan_prices(currency=region["currency"])
    # Stripe orgs fall back to a plan's USD price; INR never falls back.
    if region["provider"] == "stripe" and region["currency"] != "USD":
        have = {p.id for p, _ in pairs}
        pairs += [
            (p, pr)
            for p, pr in await db_client.list_active_plan_prices(currency="USD")
            if p.id not in have
        ]
    plans = [
        {
            "plan_id": p.id,
            "plan_price_id": pr.id,
            "name": p.name,
            "description": p.description,
            "kind": p.kind,
            "interval": p.interval,
            "minutes": p.minutes,
            "validity_days": p.validity_days,
            "price": {"amount_minor": pr.amount_minor, "currency": pr.currency},
        }
        for p, pr in sorted(pairs, key=lambda t: (t[0].sort_order, t[0].id))
        # Razorpay subscriptions are not offered yet (owner decision Q2).
        if not (region["provider"] == "razorpay" and p.kind == "subscription")
    ]
    return {
        "currency": region["currency"],
        "country": region["country"],
        "detected_country": region["detected_country"],
        "country_source": region["country_source"],
        "plans": plans,
    }


@router.put("/profile")
async def put_profile(
    body: BillingProfileRequest,
    request: Request,
    user: UserModel = Depends(require_billing_admin),
):
    org_id = user.selected_organization_id
    regions = await _regions()
    account = await db_client.get_billing_account(org_id)
    currency = geo.currency_for_country(body.country, regions)
    entity, _ = geo.entity_for_country(body.country)
    fields = body.model_dump(exclude_unset=True, exclude={"country", "name"})
    if "name" in body.model_fields_set:
        fields["billing_name"] = body.name
    if account is not None and account.bound_at is not None:
        # Same currency and entity: self-serve edit. Otherwise a super-admin rebind.
        if (account.currency, account.entity) != (currency, entity):
            raise auth_error(
                409, "country_locked", "Billing country is locked; contact support."
            )
    else:
        geo.enforce_binding(request, body.country)
    await db_client.update_billing_account(
        org_id, country=body.country, currency=currency, entity=entity, **fields
    )
    return await _state(request, org_id)
