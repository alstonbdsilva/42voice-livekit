"""Client invoice list and PDF (billing slice 12)."""

from uuid import UUID

from api.constants import (
    INVOICE_IN_COMPANY_ADDRESS,
    INVOICE_IN_COMPANY_EMAIL,
    INVOICE_IN_COMPANY_GSTIN,
    INVOICE_IN_COMPANY_NAME,
    INVOICE_COMPANY_ADDRESS,
    INVOICE_COMPANY_EMAIL,
    INVOICE_COMPANY_NAME,
    INVOICE_COMPANY_TAX_ID,
    INVOICE_COMPANY_WEBSITE,
)
from api.db import db_client
from api.services.auth.session import auth_error
from api.services.plans.invoice_pdf import build_invoice_pdf

_BILLABLE = ("succeeded", "refunded")
_DESCRIPTION = {
    "pack": "Minutes pack",
    "auto_topup": "Auto top-up",
    "subscription_initial": "Subscription",
    "subscription_renewal": "Subscription renewal",
}


def seller_block(provider: str) -> dict:
    """Seller details of the legal entity that took the payment (Razorpay = Indian
    entity). Tax ids are printed as configured; no tax is computed here."""
    if provider == "razorpay":
        return {
            "name": INVOICE_IN_COMPANY_NAME or INVOICE_COMPANY_NAME,
            "address": INVOICE_IN_COMPANY_ADDRESS,
            "email": INVOICE_IN_COMPANY_EMAIL or INVOICE_COMPANY_EMAIL,
            "website": INVOICE_COMPANY_WEBSITE,
            "tax_id": INVOICE_IN_COMPANY_GSTIN,
            "tax_id_label": "GSTIN",
        }
    return {
        "name": INVOICE_COMPANY_NAME,
        "address": INVOICE_COMPANY_ADDRESS,
        "email": INVOICE_COMPANY_EMAIL,
        "website": INVOICE_COMPANY_WEBSITE,
        "tax_id": INVOICE_COMPANY_TAX_ID,
    }


async def list_invoices(org_id: int) -> list[dict]:
    rows = await db_client.list_payments(org_id, statuses=list(_BILLABLE), limit=200)
    return [
        {
            "payment_id": str(p.id),
            "paid_at": p.paid_at,
            "amount_minor": p.amount_minor,
            "tax_minor": p.tax_minor,
            "currency": p.currency,
            "description": _DESCRIPTION.get(p.kind),
            "invoice_number": p.invoice_number,
            "invoice_url": p.invoice_url,
            "receipt_url": p.receipt_url,
            "status": p.status,
        }
        for p in rows
        if p.kind in _DESCRIPTION and p.amount_minor > 0
    ]


async def get_invoice(org_id: int, payment_id: str, user_email: str | None):
    """(redirect_url, None) or (None, pdf_bytes); 404 for anything not this org's."""
    try:
        pid = UUID(payment_id)
    except ValueError:
        pid = None
    p = await db_client.get_payment(org_id, pid) if pid else None
    if p is None or p.status not in _BILLABLE or p.kind not in _DESCRIPTION:
        raise auth_error(404, "invoice_not_found", "Invoice not found.")
    if p.invoice_url:
        return p.invoice_url, None
    account = await db_client.get_billing_account(org_id)
    plan = await db_client.get_plan(p.plan_id) if p.plan_id else None
    addr = (account.billing_address or {}) if account else {}
    pdf = build_invoice_pdf(
        {
            "invoice_number": p.invoice_number,
            "paid_at": p.paid_at,
            "customer_name": account.billing_name if account else None,
            "customer_email": user_email,
            "customer_address": "\n".join(
                str(addr[k]) for k in ("line1", "line2", "city", "state", "postal_code", "country") if addr.get(k)
            ),
            "plan_name": (plan or {}).get("name") or _DESCRIPTION[p.kind],
            "minutes": (plan or {}).get("minutes"),
            "validity_days": (plan or {}).get("validity_days"),
            "amount_cents": p.amount_minor,
            "currency": p.currency,
            "payment_method": p.payment_method_summary,
            "reference": str(p.id),
        },
        seller_block(p.provider),
    )
    return None, pdf
