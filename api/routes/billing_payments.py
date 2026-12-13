"""Client payment routes (checkout, orders, subscription, methods, ledger).

Slice 10; slice 12 adds auto-top-up. Everyone in the org may read; paying and
changing methods/subscription need `require_billing_admin`.
"""

from typing import Literal, Optional

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from api.db import db_client
from api.db.models import UserModel
from api.services.auth.depends import get_user
from api.routes.billing import _state
from api.services.billing import checkout, invoices, topup
from api.services.billing.access import require_billing_admin

router = APIRouter(prefix="/billing", tags=["billing"])


class CheckoutRequest(BaseModel):
    plan_price_id: int


class CancelRequest(BaseModel):
    at_period_end: Literal[True] = True


@router.post("/checkout")
async def post_checkout(
    body: CheckoutRequest, request: Request, user: UserModel = Depends(require_billing_admin)
):
    return await checkout.start_checkout(request, user, body.plan_price_id)


@router.get("/orders/{order_id}")
async def get_order(order_id: str, user: UserModel = Depends(get_user)):
    return await checkout.get_order(user.selected_organization_id, order_id)


@router.get("/subscription")
async def get_subscription(user: UserModel = Depends(get_user)):
    return await checkout.subscription_view(user.selected_organization_id)


@router.post("/subscription/cancel")
async def cancel_subscription(
    body: Optional[CancelRequest] = None, user: UserModel = Depends(require_billing_admin)
):
    return await checkout.cancel_subscription(user.selected_organization_id)


@router.post("/subscription/resume")
async def resume_subscription(user: UserModel = Depends(require_billing_admin)):
    return await checkout.resume_subscription(user.selected_organization_id)


@router.get("/payment-methods")
async def list_payment_methods(user: UserModel = Depends(get_user)):
    return await checkout.list_methods(user.selected_organization_id)


@router.post("/payment-methods/setup")
async def setup_payment_method(
    request: Request, user: UserModel = Depends(require_billing_admin)
):
    return await checkout.start_setup_checkout(request, user)


@router.post("/payment-methods/{method_id}/default")
async def set_default_payment_method(
    method_id: int, user: UserModel = Depends(require_billing_admin)
):
    return await checkout.set_default_method(user.selected_organization_id, method_id)


@router.delete("/payment-methods/{method_id}", status_code=204)
async def delete_payment_method(
    method_id: int, user: UserModel = Depends(require_billing_admin)
):
    await checkout.detach_method(user.selected_organization_id, method_id)
    return Response(status_code=204)


@router.get("/ledger")
async def get_ledger(
    cursor: Optional[int] = None, limit: int = 50, user: UserModel = Depends(get_user)
):
    return await db_client.list_ledger_entries(
        user.selected_organization_id, cursor=cursor, limit=limit
    )


class AutoTopupRequest(BaseModel):
    enabled: bool
    threshold_minutes: Optional[float] = None
    plan_price_id: Optional[int] = None
    monthly_cap: Optional[int] = None


@router.put("/auto-topup")
async def put_auto_topup(
    body: AutoTopupRequest, request: Request, user: UserModel = Depends(require_billing_admin)
):
    org_id = user.selected_organization_id
    await topup.configure_auto_topup(org_id, **body.model_dump())
    return await _state(request, org_id)


@router.get("/invoices")
async def get_invoices(user: UserModel = Depends(get_user)):
    return await invoices.list_invoices(user.selected_organization_id)


@router.get("/invoices/{payment_id}/pdf")
async def get_invoice_pdf(payment_id: str, user: UserModel = Depends(get_user)):
    url, pdf = await invoices.get_invoice(
        user.selected_organization_id, payment_id, getattr(user, "email", None)
    )
    if url:
        return RedirectResponse(url, status_code=302)
    return Response(
        pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="invoice-{payment_id}.pdf"'},
    )
