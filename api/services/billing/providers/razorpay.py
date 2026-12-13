"""Razorpay adapter (billing-design.md 3.4): one-off INR packs via Payment Links.

Subscriptions, saved methods and off-session charges are NOT approved yet
(owner decision Q2) and refuse with `RazorpayNotSupported` (code "not_supported").
Docs verified 2026-12-08: webhook signature = hex HMAC-SHA256 of the raw body in
`X-Razorpay-Signature`; dedupe id in `x-razorpay-event-id`; the payload carries
no livemode flag, so it comes from the key (`rzp_live_` / `rzp_test_`).
"""

import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime
from typing import Any, Mapping, Optional

import httpx

from api import constants
from api.services.billing.providers.base import (
    ChargeResult,
    CheckoutSession,
    InvalidSignature,
    NormalizedEvent,
    RawEvent,
    ReturnUrls,
)

API_BASE = "https://api.razorpay.com"
_TIMEOUT = 20.0


class RazorpayNotSupported(NotImplementedError):
    """Feature not available on Razorpay in v1; routes map `code` to a 409."""

    code = "not_supported"

    def __init__(self, feature: str):
        super().__init__(f"razorpay: {feature} is not supported yet")
        self.feature = feature


class RazorpayError(Exception):
    pass


def _uuid_or_none(value: Any) -> Optional[str]:
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, TypeError):
        return None


def _notes_order_id(*note_sets: Any) -> Optional[str]:
    for notes in note_sets:  # Razorpay sends [] instead of {} when empty
        if isinstance(notes, dict) and _uuid_or_none(notes.get("order_id")):
            return _uuid_or_none(notes["order_id"])
    return None


def _error_detail(r) -> str:
    """Razorpay's error.code / error.description only; never the raw body."""
    try:
        err = r.json().get("error") or {}
        parts = [str(err[k])[:200] for k in ("code", "description") if err.get(k)]
    except Exception:  # noqa: BLE001
        return ""
    return " " + ": ".join(parts) if parts else ""


def _ts(value: Any) -> datetime:
    return datetime.fromtimestamp(value, UTC) if value else datetime.now(UTC)


class RazorpayProvider:
    code = "razorpay"
    supports_off_session = False

    def __init__(self, key_id: str, key_secret: str, webhook_secret: str, transport=None):
        self.key_id, self.key_secret = key_id, key_secret
        self.webhook_secret = webhook_secret.encode()
        self.livemode = key_id.startswith("rzp_live_")
        self._transport = transport  # tests inject httpx.MockTransport

    async def _post(self, path: str, body: dict, headers: Optional[dict] = None) -> dict:
        async with httpx.AsyncClient(
            base_url=API_BASE, auth=(self.key_id, self.key_secret), timeout=_TIMEOUT,
            transport=self._transport,
        ) as c:
            r = await c.post(path, json=body, headers=headers)
        if r.status_code >= 400:
            raise RazorpayError(f"razorpay {path}: HTTP {r.status_code}{_error_detail(r)}")
        return r.json()

    # ---------------------------------------------------------------- checkout
    async def ensure_customer(self, *, account, email: str, name: Optional[str]) -> str:
        return ""  # no customer object: Payment Links collect contact details themselves

    async def ensure_price(self, *, plan, plan_price) -> str:
        return str(plan_price.id)  # amounts are sent per link; nothing to create remotely

    async def create_checkout(
        self, *, payment, plan, plan_price, customer_id: str, return_urls: ReturnUrls
    ) -> CheckoutSession:
        if (plan_price.currency or "").upper() != "INR":
            raise RazorpayError("razorpay checkout is INR only")
        data = await self._post(
            "/v1/payment_links",
            {
                "amount": int(plan_price.amount_minor),
                "currency": "INR",
                # reference_id is unique per link, which is the only replay guard Payment Links have
                "reference_id": str(payment.id),
                "description": plan.name[:200],
                "notes": {"order_id": str(payment.id)},
                "callback_url": return_urls.success_url,
                "callback_method": "get",
                "notify": {"sms": False, "email": False},
            },
        )
        return CheckoutSession(provider_checkout_id=data["id"], url=data["short_url"])

    async def create_subscription_checkout(self, **_):
        raise RazorpayNotSupported("subscriptions")

    async def create_setup_checkout(self, **_):
        raise RazorpayNotSupported("saved payment methods")

    async def cancel_subscription_now(self, provider_subscription_id: str) -> None:
        raise RazorpayNotSupported("subscriptions")

    async def set_cancel_at_period_end(self, provider_subscription_id: str, cancel: bool) -> None:
        raise RazorpayNotSupported("subscriptions")

    async def set_default_payment_method(self, **_) -> None:
        raise RazorpayNotSupported("saved payment methods")

    async def detach_payment_method(self, provider_pm_id: str) -> None:
        raise RazorpayNotSupported("saved payment methods")

    async def charge_off_session(self, **_) -> ChargeResult:
        raise RazorpayNotSupported("auto top-up")

    # ----------------------------------------------------------------- webhook
    def verify_webhook(self, headers: Mapping[str, str], body: bytes) -> RawEvent:
        h = {k.lower(): v for k, v in headers.items()}
        expected = hmac.new(self.webhook_secret, body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(h.get("x-razorpay-signature", ""), expected):
            raise InvalidSignature()
        data = json.loads(body)
        event_id = h.get("x-razorpay-event-id")
        if not event_id:
            raise InvalidSignature()  # cannot dedupe without it
        return RawEvent(
            provider=self.code,
            event_id=event_id,
            livemode=self.livemode,
            type=data.get("event", ""),
            occurred_at=_ts(data.get("created_at")),
            payload=data,
        )

    async def normalize(self, raw: RawEvent) -> list[NormalizedEvent]:
        p = raw.payload.get("payload") or {}
        pay = (p.get("payment") or {}).get("entity") or {}
        link = (p.get("payment_link") or {}).get("entity") or {}
        refund = (p.get("refund") or {}).get("entity") or {}

        def ev(type_: str, **kw) -> list[NormalizedEvent]:
            return [
                NormalizedEvent(
                    type=type_, provider=self.code, provider_event_id=raw.event_id,
                    occurred_at=raw.occurred_at or datetime.now(UTC), livemode=raw.livemode, **kw
                )
            ]

        if raw.type == "payment_link.paid":
            order_id = _notes_order_id(link.get("notes"), pay.get("notes")) or _uuid_or_none(
                link.get("reference_id")
            )
            return ev("payment.succeeded", **self._paid(pay, order_id))
        if raw.type == "payment.captured":
            # Payment-link payments arrive via payment_link.paid; only act here when
            # the payment itself carries our order id (idempotent if both fire).
            order_id = _notes_order_id(pay.get("notes"))
            return ev("payment.succeeded", **self._paid(pay, order_id)) if order_id else []
        if raw.type == "payment.failed":
            # A failed attempt on a payment link is not terminal (customer can retry
            # the link), so without our order id on the payment there is nothing to fail.
            order_id = _notes_order_id(pay.get("notes"))
            if not order_id:
                return []
            return ev(
                "payment.failed", order_id=order_id, provider_payment_id=pay.get("id"),
                amount_minor=pay.get("amount"), currency=pay.get("currency"),
                failure_code=pay.get("error_code") or pay.get("error_reason") or "payment_failed",
            )
        if raw.type == "refund.processed":
            if pay.get("captured") is False:  # auto-refund of an uncaptured payment
                return []
            return ev(
                "refund.succeeded", order_id=_notes_order_id(refund.get("notes")),
                provider_payment_id=refund.get("payment_id"), provider_refund_id=refund.get("id"),
                amount_minor=refund.get("amount"), currency=refund.get("currency"),
            )
        return []

    @staticmethod
    def _paid(pay: dict, order_id: Optional[str]) -> dict:
        card = pay.get("card") or {}
        return dict(
            order_id=order_id,
            provider_payment_id=pay.get("id"),
            amount_minor=pay.get("amount"),
            tax_minor=0,  # payment.tax is GST on Razorpay's fee, not tax on our price
            currency=pay.get("currency"),
            payment_method={
                "type": pay.get("method"),
                "brand": card.get("network"),
                "last4": card.get("last4"),
            },
        )


def build_provider() -> Optional[RazorpayProvider]:
    if not (
        constants.RAZORPAY_KEY_ID
        and constants.RAZORPAY_KEY_SECRET
        and constants.RAZORPAY_WEBHOOK_SECRET
    ):
        return None
    return RazorpayProvider(
        constants.RAZORPAY_KEY_ID, constants.RAZORPAY_KEY_SECRET, constants.RAZORPAY_WEBHOOK_SECRET
    )
