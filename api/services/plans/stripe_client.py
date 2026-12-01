"""Minimal Stripe Checkout client (USD only).

Uses Stripe's REST API directly so no extra dependency is needed.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from typing import Any

import httpx

from api.constants import STRIPE_SECRET_KEY, STRIPE_WEBHOOK_SECRET

_API = "https://api.stripe.com/v1"
_TOLERANCE_SECONDS = 300


class StripeNotConfigured(RuntimeError):
    pass


def is_configured() -> bool:
    return bool(STRIPE_SECRET_KEY)


def _headers() -> dict[str, str]:
    if not STRIPE_SECRET_KEY:
        raise StripeNotConfigured("STRIPE_SECRET_KEY is not set")
    return {"Authorization": f"Bearer {STRIPE_SECRET_KEY}"}


async def create_checkout_session(
    *,
    amount_cents: int,
    product_name: str,
    description: str,
    success_url: str,
    cancel_url: str,
    client_reference_id: str,
    customer_email: str | None,
    metadata: dict[str, str],
) -> dict[str, Any]:
    data: dict[str, str] = {
        "mode": "payment",
        # Printed on the invoice.
        "billing_address_collection": "required",
        "success_url": success_url,
        "cancel_url": cancel_url,
        "client_reference_id": client_reference_id,
        "line_items[0][quantity]": "1",
        "line_items[0][price_data][currency]": "usd",
        "line_items[0][price_data][unit_amount]": str(int(amount_cents)),
        "line_items[0][price_data][product_data][name]": product_name,
        "line_items[0][price_data][product_data][description]": description,
    }
    if customer_email:
        data["customer_email"] = customer_email
    for key, value in metadata.items():
        data[f"metadata[{key}]"] = str(value)
    async with httpx.AsyncClient(timeout=20) as http:
        response = await http.post(
            f"{_API}/checkout/sessions", data=data, headers=_headers()
        )
    response.raise_for_status()
    return response.json()


async def retrieve_checkout_session(
    session_id: str, *, with_charge: bool = False
) -> dict[str, Any]:
    """Fetch a Checkout session; with_charge also loads the card charge."""
    params = {"expand[]": "payment_intent.latest_charge"} if with_charge else None
    async with httpx.AsyncClient(timeout=20) as http:
        response = await http.get(
            f"{_API}/checkout/sessions/{session_id}",
            params=params,
            headers=_headers(),
        )
    response.raise_for_status()
    return response.json()


def verify_webhook_signature(
    payload: bytes,
    signature_header: str | None,
    *,
    secret: str | None = None,
    now: float | None = None,
) -> bool:
    """Check Stripe's ``Stripe-Signature`` header (HMAC-SHA256 over ``t.payload``)."""
    secret = STRIPE_WEBHOOK_SECRET if secret is None else secret
    if not secret or not signature_header:
        return False
    parts: dict[str, list[str]] = {}
    for item in signature_header.split(","):
        key, _, value = item.partition("=")
        parts.setdefault(key.strip(), []).append(value.strip())
    try:
        timestamp = int(parts["t"][0])
    except (KeyError, ValueError, IndexError):
        return False
    if abs((now if now is not None else time.time()) - timestamp) > _TOLERANCE_SECONDS:
        return False
    expected = hmac.new(
        secret.encode(), f"{timestamp}.".encode() + payload, hashlib.sha256
    ).hexdigest()
    return any(hmac.compare_digest(expected, sig) for sig in parts.get("v1", []))


def _format_address(address: dict[str, Any]) -> str:
    """Stripe's address parts as printable lines."""
    city = ", ".join(
        str(address[k]) for k in ("city", "state", "postal_code") if address.get(k)
    )
    lines = [address.get("line1"), address.get("line2"), city, address.get("country")]
    return chr(10).join(str(line) for line in lines if line)


def payment_details(session: dict[str, Any]) -> dict[str, Any]:
    """What the invoice needs from a Checkout session (all parts optional)."""
    details: dict[str, Any] = {}
    customer = session.get("customer_details") or {}
    if customer.get("name"):
        details["customer_name"] = customer["name"]
    if customer.get("email"):
        details["customer_email"] = customer["email"]
    address = _format_address(customer.get("address") or {})
    if address:
        details["customer_address"] = address
    if session.get("amount_total") is not None:
        details["amount_paid_cents"] = int(session["amount_total"])
    if session.get("currency"):
        details["currency"] = str(session["currency"]).lower()

    intent = session.get("payment_intent")
    charge = intent.get("latest_charge") if isinstance(intent, dict) else None
    if isinstance(charge, dict):
        if charge.get("receipt_url"):
            details["receipt_url"] = charge["receipt_url"]
        method = charge.get("payment_method_details") or {}
        card = method.get("card")
        if card:
            brand = str(card.get("brand") or "Card").replace("_", " ").title()
            details["payment_method"] = f"{brand} **** {card.get('last4', '')}".strip()
        elif method.get("type"):
            details["payment_method"] = str(method["type"]).replace("_", " ").title()
    return details
