"""Minutes plans: super admins price and publish them, organizations buy them.

Prices are USD. A plan's price is calculated from what the voice stack costs us
per minute plus our markup (30% by default); buyers pay through Stripe Checkout
and the minutes are credited once the payment is confirmed.
"""

from typing import Any, Literal, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from loguru import logger
from pydantic import BaseModel, Field, field_validator

from api.constants import (
    INVOICE_COMPANY_ADDRESS,
    INVOICE_COMPANY_EMAIL,
    INVOICE_COMPANY_NAME,
    INVOICE_COMPANY_TAX_ID,
    INVOICE_COMPANY_WEBSITE,
    UI_APP_URL,
)
from api.db import db_client
from api.db.models import UserModel
from api.services.auth.depends import get_superuser, get_user
from api.services.auth.scope import user_id_scope
from api.services.plans import stripe_client
from api.services.plans.finance import PERIODS, finance_summary
from api.services.plans.invoice_pdf import build_invoice_pdf
from api.services.plans import wallet as wallet_service
from api.services.billing.flags import ledger_reads_enabled
from api.services.plans.cost_model import (
    DEFAULT_ASSUMPTIONS,
    MIN_CHARGE_CENTS,
    SERVICE_TYPES,
    MissingRate,
    estimate_cost,
    merge_assumptions,
    price_cents,
)

router = APIRouter(prefix="/plans", tags=["plans"])

# The stack the starter plans were priced for; also the calculator's default.
DEFAULT_SELECTION = {
    "mode": "realtime",
    "realtime": {"provider": "openai_realtime", "model": "gpt-realtime-2.1-mini"},
    "telephony": {"provider": "twilio", "model": "india_outbound_mobile"},
}


# ----------------------------------------------------------------------- schemas
class ModelRef(BaseModel):
    provider: str
    model: str


class Selection(BaseModel):
    mode: Literal["realtime", "cascade"] = "realtime"
    realtime: Optional[ModelRef] = None
    llm: Optional[ModelRef] = None
    stt: Optional[ModelRef] = None
    tts: Optional[ModelRef] = None
    telephony: Optional[ModelRef] = None


class EstimateRequest(BaseModel):
    selection: Selection
    # Optional what-if overrides; saved assumptions are used for the rest.
    assumptions: Optional[dict[str, float]] = None


class RateUpsert(BaseModel):
    service_type: Literal["llm", "stt", "tts", "realtime", "telephony"]
    provider: str = Field(min_length=1, max_length=64)
    model: str = Field(min_length=1, max_length=128)
    input_usd_per_1m: Optional[float] = Field(default=None, ge=0)
    output_usd_per_1m: Optional[float] = Field(default=None, ge=0)
    usd_per_minute: Optional[float] = Field(default=None, ge=0)
    usd_per_1m_chars: Optional[float] = Field(default=None, ge=0)
    cached_input_usd_per_1m: Optional[float] = Field(default=None, ge=0)
    text_input_usd_per_1m: Optional[float] = Field(default=None, ge=0)
    text_cached_input_usd_per_1m: Optional[float] = Field(default=None, ge=0)
    text_output_usd_per_1m: Optional[float] = Field(default=None, ge=0)
    notes: Optional[str] = Field(default=None, max_length=1000)
    source_url: Optional[str] = Field(default=None, max_length=512)
    verified: bool = False


class PlanWrite(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: Optional[str] = Field(default=None, max_length=512)
    minutes: int = Field(ge=1, le=1_000_000)
    validity_days: int = Field(default=30, ge=1, le=3650)
    # Leave out to charge exactly cost + markup for the chosen stack.
    price_usd: Optional[float] = Field(default=None, ge=0)
    selection: Selection
    is_active: bool = True
    sort_order: int = 0

    @field_validator("name")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Name is required")
        return v


class ConfirmRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=255)


# ----------------------------------------------------------------------- helpers
async def _estimate(selection: Selection, assumptions: dict | None = None):
    saved = await db_client.get_cost_assumptions()
    merged = merge_assumptions({**saved, **(assumptions or {})})
    rates = await db_client.list_provider_rates()
    try:
        return estimate_cost(selection.model_dump(), rates, merged)
    except MissingRate as exc:
        raise HTTPException(status_code=422, detail=str(exc))


def _org_id(user: UserModel) -> int:
    org_id = getattr(user, "selected_organization_id", None)
    if org_id is None:
        raise HTTPException(status_code=403, detail="No organization selected")
    return org_id


def _is_super_admin(user: UserModel) -> bool:
    return bool(getattr(user, "is_superuser", False))


async def _wallet_payload(org_id: int, user: UserModel | None = None) -> dict[str, Any]:
    wallet = await wallet_service.get_wallet(org_id)
    wallet["purchases"] = await db_client.list_purchases(organization_id=org_id)
    # Super admins are never limited by minutes.
    wallet["unlimited"] = bool(user is not None and _is_super_admin(user))
    # Whether calls are refused without plan minutes.
    wallet["plan_required"] = not wallet["unlimited"]
    return wallet


def _intent_id(session: dict[str, Any]) -> str | None:
    intent = session.get("payment_intent")
    return intent.get("id") if isinstance(intent, dict) else intent


async def _finish_payment(session: dict[str, Any]) -> bool:
    """Credit a paid Checkout session once and keep its invoice details.

    Returns True when this call is the one that credited the minutes.
    """
    session_id = session["id"]
    _, newly = await db_client.mark_purchase_paid(
        session_id, _intent_id(session), stripe_client.payment_details(session)
    )
    if newly and stripe_client.is_configured() and not isinstance(
        session.get("payment_intent"), dict
    ):
        # Webhooks carry no card or receipt; ask Stripe once. The minutes are
        # already credited, so a failure here only leaves the invoice plainer.
        try:
            full = await stripe_client.retrieve_checkout_session(
                session_id, with_charge=True
            )
            await db_client.update_purchase_details(
                session_id, stripe_client.payment_details(full)
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not load card details for {}: {}", session_id, exc)
    return newly


# ------------------------------------------------------------- super admin: rates
@router.get("/admin/overview")
async def admin_overview(_: UserModel = Depends(get_superuser)):
    """Everything the pricing screen needs in one call."""
    saved = await db_client.get_cost_assumptions()
    return {
        "rates": await db_client.list_provider_rates(),
        "assumptions": merge_assumptions(saved),
        "default_assumptions": DEFAULT_ASSUMPTIONS,
        "default_selection": DEFAULT_SELECTION,
        "service_types": list(SERVICE_TYPES),
        "plans": await db_client.list_plans(include_inactive=True),
        "stripe_configured": stripe_client.is_configured(),
    }


@router.put("/admin/rates")
async def admin_upsert_rate(body: RateUpsert, _: UserModel = Depends(get_superuser)):
    data = body.model_dump()
    needs = {
        "llm": ("input_usd_per_1m", "output_usd_per_1m"),
        "realtime": (),
        "stt": ("usd_per_minute",),
        "tts": (),
        "telephony": ("usd_per_minute",),
    }[body.service_type]
    for field in needs:
        if data.get(field) is None:
            raise HTTPException(status_code=422, detail=f"{field} is required for {body.service_type}")
    if body.service_type == "tts" and data["usd_per_1m_chars"] is None and data["usd_per_minute"] is None:
        raise HTTPException(status_code=422, detail="Give a price per 1M characters or per minute")
    if body.service_type == "realtime" and data["usd_per_minute"] is None and (
        data["input_usd_per_1m"] is None or data["output_usd_per_1m"] is None
    ):
        raise HTTPException(status_code=422, detail="Give audio token prices or a flat price per minute")
    return await db_client.upsert_provider_rate(data)


@router.delete("/admin/rates/{rate_id}", status_code=204)
async def admin_delete_rate(rate_id: int, _: UserModel = Depends(get_superuser)):
    if not await db_client.delete_provider_rate(rate_id):
        raise HTTPException(status_code=404, detail="Rate not found")


@router.put("/admin/assumptions")
async def admin_set_assumptions(
    body: dict[str, float], _: UserModel = Depends(get_superuser)
):
    unknown = set(body) - set(DEFAULT_ASSUMPTIONS)
    if unknown:
        raise HTTPException(status_code=422, detail=f"Unknown assumption: {sorted(unknown)[0]}")
    if any(v < 0 for v in body.values()):
        raise HTTPException(status_code=422, detail="Assumptions cannot be negative")
    await db_client.set_cost_assumptions(body)
    return merge_assumptions(body)


@router.post("/admin/estimate")
async def admin_estimate(body: EstimateRequest, _: UserModel = Depends(get_superuser)):
    """Live cost per minute for a voice stack, and the price after markup."""
    return (await _estimate(body.selection, body.assumptions)).as_dict()


# -------------------------------------------------------------- super admin: plans
@router.post("/admin/plans", status_code=201)
async def admin_create_plan(body: PlanWrite, user: UserModel = Depends(get_superuser)):
    data = await _plan_fields(body)
    return await db_client.create_plan(data, getattr(user, "id", None))


@router.put("/admin/plans/{plan_id}")
async def admin_update_plan(
    plan_id: int, body: PlanWrite, _: UserModel = Depends(get_superuser)
):
    updated = await db_client.update_plan(plan_id, await _plan_fields(body))
    if updated is None:
        raise HTTPException(status_code=404, detail="Plan not found")
    return updated


@router.delete("/admin/plans/{plan_id}")
async def admin_delete_plan(plan_id: int, _: UserModel = Depends(get_superuser)):
    outcome = await db_client.delete_plan(plan_id)
    if outcome is None:
        raise HTTPException(status_code=404, detail="Plan not found")
    return {"result": outcome}


@router.get("/admin/purchases")
async def admin_purchases(_: UserModel = Depends(get_superuser)):
    return {"purchases": await db_client.list_purchases(limit=200)}


@router.get("/admin/finance")
async def admin_finance(months: int = 12, _: UserModel = Depends(get_superuser)):
    """Platform revenue, estimated provider cost and sales (super admin only)."""
    if months not in PERIODS:
        raise HTTPException(status_code=422, detail="months must be 3, 6 or 12")
    return await finance_summary(months)


async def _plan_fields(body: PlanWrite) -> dict[str, Any]:
    est = await _estimate(body.selection)
    if body.price_usd is None:
        cents = price_cents(body.minutes, est.price_per_minute)
    else:
        cents = round(body.price_usd * 100)
    if cents < MIN_CHARGE_CENTS:
        raise HTTPException(
            status_code=422,
            detail=f"The price must be at least ${MIN_CHARGE_CENTS / 100:.2f} (Stripe's minimum)",
        )
    return {
        "name": body.name,
        "description": body.description,
        "minutes": body.minutes,
        "validity_days": body.validity_days,
        "price_usd_cents": cents,
        "cost_per_minute_usd": est.cost_per_minute,
        "markup_percent": est.markup_percent,
        "stack": body.selection.model_dump(),
        "is_active": body.is_active,
        "sort_order": body.sort_order,
    }


# ------------------------------------------------------------------------ buyers
@router.get("")
async def list_plans_for_sale(user: UserModel = Depends(get_user)):
    plans = await db_client.list_plans()
    # Buyers see price and size only, never our cost or margin.
    public = [
        {
            k: p[k]
            for k in (
                "id",
                "name",
                "description",
                "minutes",
                "validity_days",
                "price_usd",
                "price_usd_cents",
                "price_per_minute_usd",
            )
        }
        for p in plans
    ]
    return {"plans": public, "stripe_configured": stripe_client.is_configured()}


@router.get("/my-wallet")
async def my_wallet(user: UserModel = Depends(get_user)):
    return await _wallet_payload(_org_id(user), user)


def _display_name(user: UserModel) -> str | None:
    name = getattr(user, "full_name", None)
    return name if isinstance(name, str) and name else None


@router.get("/blocked-calls")
async def blocked_calls(user: UserModel = Depends(get_user)):
    """Calls refused for lack of a plan, newest first (for notifications)."""
    return {
        "calls": await db_client.list_blocked_calls(
            _org_id(user), agent_owner_id=await user_id_scope(user)
        )
    }


def _legacy_checkout_gone() -> HTTPException:
    return HTTPException(
        status_code=410,
        detail={
            "code": "legacy_checkout_disabled",
            "message": "This checkout is retired. Please buy from the Billing page.",
        },
    )


@router.post("/{plan_id}/checkout")
async def checkout(plan_id: int, user: UserModel = Depends(get_user)):
    if await ledger_reads_enabled():
        raise _legacy_checkout_gone()
    org_id = _org_id(user)
    if _is_super_admin(user):
        raise HTTPException(
            status_code=400, detail="Super admins have unlimited minutes and do not need a plan"
        )
    plan = await db_client.get_plan(plan_id)
    if plan is None or not plan["is_active"]:
        raise HTTPException(status_code=404, detail="Plan not found")
    if not stripe_client.is_configured():
        raise HTTPException(status_code=503, detail="Online payments are not set up yet")

    base = UI_APP_URL.rstrip("/")
    try:
        session = await stripe_client.create_checkout_session(
            amount_cents=plan["price_usd_cents"],
            product_name=f"{plan['name']} - {plan['minutes']} call minutes",
            description=f"Valid for {plan['validity_days']} days after purchase",
            success_url=f"{base}/plans?checkout=success&session_id={{CHECKOUT_SESSION_ID}}",
            cancel_url=f"{base}/plans?checkout=cancelled",
            client_reference_id=str(org_id),
            customer_email=getattr(user, "email", None),
            metadata={"organization_id": org_id, "plan_id": plan_id},
        )
    except httpx.HTTPError as exc:
        logger.error("Stripe checkout creation failed: {}", exc)
        raise HTTPException(status_code=502, detail="Could not start the payment. Please try again.")

    await db_client.create_pending_purchase(
        organization_id=org_id,
        user_id=getattr(user, "id", None),
        plan=plan,
        stripe_session_id=session["id"],
        customer_name=_display_name(user),
        customer_email=getattr(user, "email", None),
    )
    return {"checkout_url": session["url"]}


@router.post("/confirm")
async def confirm(body: ConfirmRequest, user: UserModel = Depends(get_user)):
    """Called when the buyer returns from Stripe; also works without webhooks."""
    if await ledger_reads_enabled():
        raise _legacy_checkout_gone()
    org_id = _org_id(user)
    purchase = await db_client.get_purchase_by_session(body.session_id)
    if purchase is None or purchase["organization_id"] != org_id:
        raise HTTPException(status_code=404, detail="Purchase not found")
    if purchase["status"] != "paid":
        try:
            session = await stripe_client.retrieve_checkout_session(
                body.session_id, with_charge=True
            )
        except (httpx.HTTPError, stripe_client.StripeNotConfigured) as exc:
            logger.error("Stripe session lookup failed: {}", exc)
            raise HTTPException(status_code=502, detail="Could not confirm the payment yet")
        if session.get("payment_status") == "paid":
            await _finish_payment(session)
    result = await _wallet_payload(org_id, user)
    result["purchase"] = await db_client.get_purchase_by_session(body.session_id)
    return result


@router.post("/stripe/webhook")
async def stripe_webhook(request: Request):
    if await ledger_reads_enabled():
        # Minutes credited here would be unusable; 200 so Stripe stops retrying.
        logger.warning("Ignoring legacy plans Stripe webhook: ledger reads are on")
        return {"received": True, "ignored": True}
    payload = await request.body()
    if not stripe_client.verify_webhook_signature(
        payload, request.headers.get("stripe-signature")
    ):
        raise HTTPException(status_code=400, detail="Invalid signature")
    event = await request.json()
    if event.get("type") in (
        "checkout.session.completed",
        "checkout.session.async_payment_succeeded",
    ):
        obj = (event.get("data") or {}).get("object") or {}
        if obj.get("payment_status") == "paid" and obj.get("id"):
            newly = await _finish_payment(obj)
            if newly:
                logger.info("Plan purchase paid via webhook: session {}", obj["id"])
    return {"received": True}


# --------------------------------------------------------------- purchase details
async def _own_purchase(purchase_id: int, user: UserModel) -> dict[str, Any]:
    purchase = await db_client.get_purchase(purchase_id)
    allowed = purchase is not None and (
        _is_super_admin(user) or purchase["organization_id"] == _org_id(user)
    )
    if not allowed or purchase["status"] != "paid":
        # Same answer for "not yours" and "not there".
        raise HTTPException(status_code=404, detail="Purchase not found")
    return purchase


@router.get("/purchases/{purchase_id}")
async def purchase_details(purchase_id: int, user: UserModel = Depends(get_user)):
    return await _own_purchase(purchase_id, user)


@router.get("/purchases/{purchase_id}/invoice")
async def purchase_invoice(purchase_id: int, user: UserModel = Depends(get_user)):
    p = await _own_purchase(purchase_id, user)
    pdf = build_invoice_pdf(
        {
            "invoice_number": p["invoice_number"],
            "paid_at": p["paid_at"],
            "expires_at": p["expires_at"],
            "customer_name": p["customer_name"],
            "customer_email": p["customer_email"],
            "customer_address": p.get("customer_address"),
            "plan_name": p["plan_name"],
            "minutes": p["minutes"],
            "validity_days": p["validity_days"],
            "amount_cents": p["amount_paid_cents"],
            "currency": p["currency"],
            "payment_method": p["payment_method"],
            "reference": p["payment_reference"],
        },
        seller={
            "name": INVOICE_COMPANY_NAME,
            "address": INVOICE_COMPANY_ADDRESS,
            "email": INVOICE_COMPANY_EMAIL,
            "website": INVOICE_COMPANY_WEBSITE,
            "tax_id": INVOICE_COMPANY_TAX_ID,
        },
    )
    filename = f"invoice-{p['invoice_number'] or p['id']}.pdf"
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
