"""Stripe adapter (billing-design.md 3.3): hosted Checkout for packs,
subscriptions and saving a payment method, an off-session invoice for auto
top-up, and webhook verification + normalisation. Raw httpx like
`services/plans/stripe_client.py`, no SDK.

Test vs live is read only from the key prefix (`livemode`); nothing else in
this module branches on it.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import UTC, datetime
from typing import Any, Mapping, Optional, Sequence

import httpx
from loguru import logger

from api.constants import (
    STRIPE_AUTOMATIC_TAX,
    STRIPE_CHECKOUT_METHODS_PAYMENT,
    STRIPE_CHECKOUT_METHODS_SUBSCRIPTION,
    STRIPE_OFF_SESSION_METHODS,
    STRIPE_SECRET_KEY,
    STRIPE_WEBHOOK_SECRET,
    UI_APP_URL,
)
from api.services.billing.providers.base import (
    ChargeResult,
    CheckoutSession,
    InvalidSignature,
    NormalizedEvent,
    RawEvent,
    ReturnUrls,
)

_API = "https://api.stripe.com/v1"
# Pinned for our own requests. Webhook payloads follow the endpoint's version,
# so normalize() accepts both the old and the new invoice shapes.
STRIPE_API_VERSION = "2026-11-18.endive"
TOLERANCE_SECONDS = 300

# Stripe subscription status -> subscriptions.status CHECK values.
_SUB_STATUS = {
    "incomplete": "incomplete",
    "incomplete_expired": "canceled",
    "trialing": "active",
    "active": "active",
    "past_due": "past_due",
    "unpaid": "past_due",
    "paused": "past_due",
    "canceled": "canceled",
}


class StripeError(Exception):
    def __init__(self, status: int, body: dict):
        err = (body or {}).get("error") or {}
        self.status = status
        self.code = err.get("code")
        self.decline_code = err.get("decline_code")
        self.message = err.get("message") or f"stripe http {status}"
        super().__init__(self.message)


def _flat(data: Any, prefix: str = "") -> dict[str, str]:
    """Nested dict/list -> Stripe's bracketed form encoding."""
    out: dict[str, str] = {}
    if isinstance(data, dict):
        for k, v in data.items():
            out.update(_flat(v, f"{prefix}[{k}]" if prefix else str(k)))
    elif isinstance(data, (list, tuple)):
        for i, v in enumerate(data):
            out.update(_flat(v, f"{prefix}[{i}]"))
    elif data is not None:
        out[prefix] = "true" if data is True else "false" if data is False else str(data)
    return out


def _ts(value) -> Optional[datetime]:
    return datetime.fromtimestamp(int(value), UTC) if value else None


def _livemode_from_key(key: str) -> Optional[bool]:
    if key.startswith(("sk_live_", "rk_live_")):
        return True
    if key.startswith(("sk_test_", "rk_test_")):
        return False
    return None


def _pm_summary(pm: dict, default: bool = False) -> dict:
    kind = pm.get("type") or "card"
    d = pm.get(kind) or {}
    return {
        "provider_pm_id": pm["id"],
        "type": kind,
        "brand": d.get("brand"),
        "last4": d.get("last4"),
        "exp_month": d.get("exp_month"),
        "exp_year": d.get("exp_year"),
        "fingerprint": d.get("fingerprint"),
        "country": d.get("country"),
        "default": default,
    }


class StripeProvider:
    code = "stripe"
    supports_off_session = True

    def __init__(
        self,
        secret_key: str,
        webhook_secret: str = "",
        *,
        livemode: bool,
        automatic_tax: bool = False,
        methods_payment: Sequence[str] = (),
        methods_subscription: Sequence[str] = (),
        off_session_methods: Sequence[str] = ("card",),
        transport: Optional[httpx.AsyncBaseTransport] = None,
        now=time.time,
    ):
        self._key = secret_key
        self._whsec = webhook_secret
        self.livemode = livemode
        self._auto_tax = automatic_tax
        self._methods = {"payment": list(methods_payment), "subscription": list(methods_subscription)}
        self._off_session = list(off_session_methods)
        self._transport = transport
        self._now = now

    # ---------------------------------------------------------------- http
    async def _req(
        self,
        method: str,
        path: str,
        data: Optional[dict] = None,
        *,
        params: Optional[dict] = None,
        idem: Optional[str] = None,
    ) -> dict:
        headers = {"Authorization": f"Bearer {self._key}", "Stripe-Version": STRIPE_API_VERSION}
        if idem:
            headers["Idempotency-Key"] = idem
        async with httpx.AsyncClient(timeout=20, transport=self._transport) as http:
            r = await http.request(
                method,
                f"{_API}{path}",
                data=_flat(data) if data is not None else None,
                params=_flat(params) if params else None,
                headers=headers,
            )
        body = r.json() if r.content else {}
        if r.status_code >= 400:
            raise StripeError(r.status_code, body)
        return body

    async def _get_or_none(self, path: str, params: Optional[dict] = None) -> Optional[dict]:
        try:
            return await self._req("GET", path, params=params)
        except StripeError as e:
            if e.status == 404 or e.code == "resource_missing":
                return None
            raise

    # ------------------------------------------------------ customer, price
    async def ensure_customer(self, *, account, email: str, name: Optional[str]) -> str:
        cid = account.provider_customer_id
        if cid and account.livemode == self.livemode:
            found = await self._get_or_none(f"/customers/{cid}")
            if found and not found.get("deleted"):
                return cid
        # Stored id is from the other mode or gone: make a new one.
        c = await self._req(
            "POST",
            "/customers",
            {
                "email": email,
                "name": name,
                "metadata": {"organization_id": account.organization_id},
            },
            idem=f"cus-{account.organization_id}-{int(self.livemode)}-{cid or 'new'}",
        )
        return c["id"]

    async def ensure_price(self, *, plan, plan_price) -> str:
        pid = plan_price.provider_price_id
        if pid and plan_price.provider_livemode == self.livemode:
            found = await self._get_or_none(f"/prices/{pid}")
            if found and found.get("active"):
                return pid
        data: dict[str, Any] = {
            "currency": plan_price.currency.lower(),
            "unit_amount": plan_price.amount_minor,
            "tax_behavior": "exclusive",  # prices are tax-exclusive (design 9.3)
            "product_data": {"name": plan.name},
            "metadata": {"plan_price_id": plan_price.id, "plan_id": plan.id},
        }
        if plan.kind == "subscription":
            data["recurring"] = {"interval": plan.interval}
        p = await self._req(
            "POST", "/prices", data, idem=f"price-{plan_price.id}-{int(self.livemode)}-{pid or 'new'}"
        )
        return p["id"]

    # ------------------------------------------------------------- checkout
    def _checkout_base(self, mode: str, payment, customer_id: str, urls: ReturnUrls) -> dict:
        oid = str(payment.id)
        data: dict[str, Any] = {
            "mode": mode,
            "customer": customer_id,
            "client_reference_id": oid,
            "metadata": {"order_id": oid},
            "success_url": urls.success_url,
            "cancel_url": urls.cancel_url,
            "billing_address_collection": "required",
            "customer_update": {"address": "auto", "name": "auto"},
        }
        if mode != "setup":  # tax settings do not apply to setup mode
            data["tax_id_collection"] = {"enabled": True}
            data["automatic_tax"] = {"enabled": self._auto_tax}
        if self._methods.get(mode):  # otherwise dynamic payment methods
            data["payment_method_types"] = self._methods[mode]
        return data

    async def _checkout(self, data: dict, payment) -> CheckoutSession:
        s = await self._req("POST", "/checkout/sessions", data, idem=f"checkout-{payment.id}")
        return CheckoutSession(provider_checkout_id=s["id"], url=s["url"])

    async def create_checkout(self, *, payment, plan, plan_price, customer_id, return_urls):
        price = await self.ensure_price(plan=plan, plan_price=plan_price)
        oid = str(payment.id)
        data = self._checkout_base("payment", payment, customer_id, return_urls)
        data["line_items"] = [{"price": price, "quantity": 1}]
        data["payment_intent_data"] = {"metadata": {"order_id": oid}}
        # Per method, not top level: a top-level setup_future_usage hides PayPal and any
        # other method that cannot save. Saved cards still serve auto top-up.
        if self._off_session:
            data["payment_method_options"] = {
                m: {"setup_future_usage": "off_session"} for m in self._off_session
            }
        data["invoice_creation"] = {
            "enabled": True,
            "invoice_data": {"metadata": {"order_id": oid, "kind": "pack"}},
        }
        return await self._checkout(data, payment)

    async def create_subscription_checkout(self, *, payment, plan, plan_price, customer_id, return_urls):
        price = await self.ensure_price(plan=plan, plan_price=plan_price)
        data = self._checkout_base("subscription", payment, customer_id, return_urls)
        data["line_items"] = [{"price": price, "quantity": 1}]
        data["subscription_data"] = {"metadata": {"order_id": str(payment.id)}}
        return await self._checkout(data, payment)

    async def create_setup_checkout(self, *, payment, customer_id, currency, return_urls):
        data = self._checkout_base("setup", payment, customer_id, return_urls)
        data["currency"] = currency.lower()  # required in setup mode with dynamic methods
        data["setup_intent_data"] = {"metadata": {"order_id": str(payment.id)}}
        return await self._checkout(data, payment)

    # ------------------------------------------------- subscription, methods
    async def set_cancel_at_period_end(self, provider_subscription_id: str, cancel: bool) -> None:
        await self._req("POST", f"/subscriptions/{provider_subscription_id}", {"cancel_at_period_end": cancel})

    async def cancel_subscription_now(self, provider_subscription_id: str) -> None:
        await self._req("DELETE", f"/subscriptions/{provider_subscription_id}")

    async def set_default_payment_method(self, *, customer_id, provider_pm_id, provider_subscription_id):
        await self._req(
            "POST", f"/customers/{customer_id}", {"invoice_settings": {"default_payment_method": provider_pm_id}}
        )
        if provider_subscription_id:
            await self._req(
                "POST", f"/subscriptions/{provider_subscription_id}", {"default_payment_method": provider_pm_id}
            )

    async def detach_payment_method(self, provider_pm_id: str) -> None:
        await self._req("POST", f"/payment_methods/{provider_pm_id}/detach")

    # ----------------------------------------------------- off-session charge
    async def charge_off_session(self, *, payment, plan_price, customer_id, provider_pm_id):
        oid, k = str(payment.id), f"topup-{payment.id}"
        meta = {"order_id": oid, "kind": "auto_topup"}
        cur = plan_price.currency.lower()
        inv = await self._req(
            "POST",
            "/invoices",
            {
                "customer": customer_id,
                "currency": cur,
                "collection_method": "charge_automatically",
                "auto_advance": False,
                "pending_invoice_items_behavior": "exclude",
                "default_payment_method": provider_pm_id,
                "automatic_tax": {"enabled": self._auto_tax},
                "metadata": meta,
            },
            idem=f"{k}-invoice",
        )
        await self._req(
            "POST",
            "/invoiceitems",
            {
                "customer": customer_id,
                "invoice": inv["id"],
                "amount": plan_price.amount_minor,
                "currency": cur,
                "tax_behavior": "exclusive",
                "description": "Auto top-up",
                "metadata": meta,
            },
            idem=f"{k}-item",
        )
        await self._req("POST", f"/invoices/{inv['id']}/finalize", {"auto_advance": False}, idem=f"{k}-finalize")
        try:
            paid = await self._req(
                "POST",
                f"/invoices/{inv['id']}/pay",
                {"payment_method": provider_pm_id, "off_session": True},
                idem=f"{k}-pay",
            )
        except StripeError as e:
            if e.status < 500 and e.status != 429:
                return await self._charge_failure(inv["id"], e)
            raise
        if paid.get("status") == "paid":
            return ChargeResult("succeeded", provider_invoice_id=inv["id"])
        return ChargeResult("requires_action", provider_invoice_id=inv["id"], action_url=paid.get("hosted_invoice_url"))

    async def _charge_failure(self, invoice_id: str, e: StripeError) -> ChargeResult:
        # 3DS demanded: the hosted invoice page is where the user authenticates.
        if e.code == "authentication_required":
            inv = await self._get_or_none(f"/invoices/{invoice_id}") or {}
            return ChargeResult(
                "requires_action", provider_invoice_id=invoice_id, action_url=inv.get("hosted_invoice_url"),
                failure_code=e.code,
            )
        return ChargeResult("failed", provider_invoice_id=invoice_id, failure_code=e.decline_code or e.code)

    # -------------------------------------------------------------- webhooks
    def verify_webhook(self, headers: Mapping[str, str], body: bytes) -> RawEvent:
        h = {k.lower(): v for k, v in headers.items()}
        sig = h.get("stripe-signature") or ""
        if not self._whsec or not sig:
            raise InvalidSignature()
        t, v1 = None, []
        for part in sig.split(","):
            k, _, v = part.partition("=")
            if k.strip() == "t":
                t = v.strip()
            elif k.strip() == "v1":  # ignore v0 (sandbox-only fake) and debug entries
                v1.append(v.strip())
        try:
            ts = int(t)
        except (TypeError, ValueError):
            raise InvalidSignature()
        expected = hmac.new(self._whsec.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
        if not any(hmac.compare_digest(expected, s) for s in v1):
            raise InvalidSignature()
        if abs(self._now() - ts) > TOLERANCE_SECONDS:
            raise InvalidSignature()
        try:
            ev = json.loads(body)
            return RawEvent(
                provider="stripe",
                event_id=ev["id"],
                livemode=bool(ev["livemode"]),
                type=ev["type"],
                occurred_at=_ts(ev.get("created")),
                payload=ev,
            )
        except (ValueError, KeyError, TypeError):
            raise InvalidSignature()

    async def normalize(self, raw: RawEvent) -> list[NormalizedEvent]:
        handler = getattr(self, "_n_" + raw.type.replace(".", "_"), None)
        if handler is None:
            return []
        return await handler(raw, raw.payload["data"]["object"])

    @staticmethod
    def _ev(raw: RawEvent, type_: str, **kw) -> NormalizedEvent:
        return NormalizedEvent(
            type=type_, provider="stripe", provider_event_id=raw.event_id,
            occurred_at=raw.occurred_at or datetime.now(UTC), livemode=raw.livemode, **kw,
        )

    # -- helpers that may call Stripe
    async def _pm_from(self, pm_id_or_obj, default: bool = False) -> Optional[dict]:
        if not pm_id_or_obj:
            return None
        pm = pm_id_or_obj
        if isinstance(pm, str):
            pm = await self._get_or_none(f"/payment_methods/{pm}")
        return _pm_summary(pm, default) if pm else None

    async def _intent_pm(self, intent_id: Optional[str]) -> Optional[dict]:
        if not intent_id:
            return None
        pi = await self._get_or_none(f"/payment_intents/{intent_id}", {"expand": ["payment_method"]})
        return await self._pm_from((pi or {}).get("payment_method"))

    async def _invoice_pi(self, invoice: dict) -> Optional[str]:
        """Invoice -> PaymentIntent. Invoices no longer carry `payment_intent`;
        it is under `payments` (not returned by default, so expand it)."""
        if invoice.get("payment_intent"):  # older payload shape
            return invoice["payment_intent"]
        inv = await self._get_or_none(f"/invoices/{invoice['id']}", {"expand": ["payments"]})
        for p in ((inv or {}).get("payments") or {}).get("data", []):
            pay = p.get("payment") or {}
            if pay.get("type") == "payment_intent" and pay.get("payment_intent"):
                return pay["payment_intent"]
        return None

    @staticmethod
    def _inv_sub(inv: dict) -> tuple[Optional[str], dict]:
        det = (inv.get("parent") or {}).get("subscription_details") or {}
        return det.get("subscription") or inv.get("subscription"), (
            det.get("metadata") or inv.get("subscription_details", {}).get("metadata") or {}
        )

    @staticmethod
    def _sub_fields(sub: dict) -> dict:
        item = ((sub.get("items") or {}).get("data") or [{}])[0]
        return dict(
            status=_SUB_STATUS.get(sub.get("status"), "incomplete"),
            cancel_at_period_end=bool(sub.get("cancel_at_period_end")),
            # periods moved from the subscription to its items in 2025 versions
            period_start=_ts(item.get("current_period_start") or sub.get("current_period_start")),
            period_end=_ts(item.get("current_period_end") or sub.get("current_period_end")),
        )

    @staticmethod
    def _tax(inv: dict) -> int:
        return sum(
            int(t.get("amount") or 0)
            for t in inv.get("total_taxes") or []
            if t.get("tax_behavior") == "exclusive"
        )

    # -- checkout
    async def _session(self, raw: RawEvent, s: dict) -> list[NormalizedEvent]:
        mode = s.get("mode")
        oid = (s.get("metadata") or {}).get("order_id") or s.get("client_reference_id")
        common = dict(order_id=oid, provider_customer_id=s.get("customer"))
        if mode == "payment":
            if s.get("payment_status") not in ("paid", "no_payment_required"):
                return []  # async method still pending; async_payment_succeeded follows
            pm = await self._intent_pm(s.get("payment_intent"))
            invoice_url = None
            if s.get("invoice"):
                invoice_url = ((await self._get_or_none(f"/invoices/{s['invoice']}")) or {}).get("hosted_invoice_url")
            out = [
                self._ev(
                    raw, "payment.succeeded", **common,
                    provider_payment_id=s.get("payment_intent"), provider_invoice_id=s.get("invoice"),
                    amount_minor=s.get("amount_total"),
                    tax_minor=(s.get("total_details") or {}).get("amount_tax") or 0,
                    currency=(s.get("currency") or "").upper(), payment_method=pm, invoice_url=invoice_url,
                )
            ]
            if pm:
                out.append(self._ev(raw, "payment_method.saved", **common, payment_method=pm))
            return out
        if mode == "subscription":
            sub = await self._get_or_none(f"/subscriptions/{s['subscription']}", {"expand": ["default_payment_method"]})
            if not sub:
                return []
            out = [
                self._ev(raw, "subscription.updated", **common, provider_subscription_id=sub["id"], **self._sub_fields(sub))
            ]
            pm = await self._pm_from(sub.get("default_payment_method"))
            if pm:
                out.append(self._ev(raw, "payment_method.saved", **common, provider_subscription_id=sub["id"], payment_method=pm))
            return out
        if mode == "setup":
            si = await self._get_or_none(f"/setup_intents/{s['setup_intent']}", {"expand": ["payment_method"]})
            pm = await self._pm_from((si or {}).get("payment_method"), default=True)
            return [self._ev(raw, "payment_method.saved", **common, payment_method=pm)] if pm else []
        return []

    async def _n_checkout_session_completed(self, raw, s):
        return await self._session(raw, s)

    async def _n_checkout_session_async_payment_succeeded(self, raw, s):
        return await self._session(raw, s)

    async def _session_failed(self, raw, s, code):
        oid = (s.get("metadata") or {}).get("order_id") or s.get("client_reference_id")
        return [self._ev(raw, "payment.failed", order_id=oid, provider_customer_id=s.get("customer"), failure_code=code)]

    async def _n_checkout_session_async_payment_failed(self, raw, s):
        return await self._session_failed(raw, s, "async_payment_failed")

    async def _n_checkout_session_expired(self, raw, s):
        return await self._session_failed(raw, s, "checkout_expired")

    # -- invoices
    async def _n_invoice_paid(self, raw, inv):
        sub_id, sub_meta = self._inv_sub(inv)
        meta = inv.get("metadata") or {}
        if not sub_id and meta.get("kind") != "auto_topup":
            return []  # pack invoice made by Checkout: handled via the session event
        pi = await self._invoice_pi(inv)
        lines = (inv.get("lines") or {}).get("data") or [{}]
        period = lines[0].get("period") or {}
        common = dict(
            provider_customer_id=inv.get("customer"), provider_payment_id=pi, provider_invoice_id=inv["id"],
            amount_minor=inv.get("amount_paid"), tax_minor=self._tax(inv), currency=(inv.get("currency") or "").upper(),
            invoice_url=inv.get("hosted_invoice_url"), payment_method=await self._intent_pm(pi),
        )
        if sub_id:
            # Only the first invoice maps to our order; renewals get their own payment row.
            first = inv.get("billing_reason") == "subscription_create"
            return [
                self._ev(
                    raw, "subscription.renewed", **common, provider_subscription_id=sub_id,
                    order_id=sub_meta.get("order_id") if first else None,
                    period_start=_ts(period.get("start")), period_end=_ts(period.get("end")),
                )
            ]
        return [self._ev(raw, "payment.succeeded", **common, order_id=meta.get("order_id"))]

    async def _n_invoice_payment_failed(self, raw, inv):
        sub_id, _ = self._inv_sub(inv)
        meta = inv.get("metadata") or {}
        base = dict(provider_customer_id=inv.get("customer"), provider_invoice_id=inv["id"], attempt=inv.get("attempt_count"))
        if sub_id:
            return [self._ev(raw, "subscription.past_due", **base, provider_subscription_id=sub_id)]
        if meta.get("kind") != "auto_topup":
            return []
        code = None
        pi_id = await self._invoice_pi(inv)
        if pi_id:
            pi = await self._get_or_none(f"/payment_intents/{pi_id}")
            err = (pi or {}).get("last_payment_error") or {}
            code = err.get("decline_code") or err.get("code")
        return [self._ev(raw, "payment.failed", **base, order_id=meta.get("order_id"), failure_code=code or "payment_failed")]

    async def _n_invoice_payment_action_required(self, raw, inv):
        sub_id, _ = self._inv_sub(inv)
        meta = inv.get("metadata") or {}
        return [
            self._ev(
                raw, "payment.action_required", provider_customer_id=inv.get("customer"),
                provider_invoice_id=inv["id"], provider_subscription_id=sub_id, order_id=meta.get("order_id"),
                action_url=inv.get("hosted_invoice_url"), invoice_url=inv.get("hosted_invoice_url"),
            )
        ]

    # -- subscriptions
    async def _n_customer_subscription_updated(self, raw, sub):
        return [
            self._ev(
                raw, "subscription.updated", provider_customer_id=sub.get("customer"), provider_subscription_id=sub["id"],
                order_id=(sub.get("metadata") or {}).get("order_id"), **self._sub_fields(sub),
            )
        ]

    async def _n_customer_subscription_deleted(self, raw, sub):
        return [
            self._ev(raw, "subscription.canceled", provider_customer_id=sub.get("customer"), provider_subscription_id=sub["id"])
        ]

    # -- payment methods
    async def _n_payment_method_detached(self, raw, pm):
        return [self._ev(raw, "payment_method.removed", payment_method={"provider_pm_id": pm["id"]})]

    async def _n_payment_method_updated(self, raw, pm):
        return [
            self._ev(raw, "payment_method.saved", provider_customer_id=pm.get("customer"), payment_method=_pm_summary(pm))
        ]

    _n_payment_method_automatically_updated = _n_payment_method_updated

    # -- refunds, disputes
    async def _n_charge_refunded(self, raw, ch):
        """One event per succeeded refund: the ledger keys on the refund id, so
        re-listing already applied refunds is harmless."""
        refunds = await self._req("GET", "/refunds", params={"charge": ch["id"], "limit": 100})
        return [
            self._ev(
                raw, "refund.succeeded", provider_customer_id=ch.get("customer"),
                provider_payment_id=ch.get("payment_intent"), provider_invoice_id=ch.get("invoice"),
                provider_refund_id=r["id"], amount_minor=r["amount"], currency=(r.get("currency") or "").upper(),
            )
            for r in refunds.get("data", [])
            if r.get("status") == "succeeded"
        ]

    async def _n_charge_dispute_created(self, raw, d):
        pi = d.get("payment_intent")
        if not pi and d.get("charge"):
            pi = ((await self._get_or_none(f"/charges/{d['charge']}")) or {}).get("payment_intent")
        return [
            self._ev(
                raw, "dispute.opened", provider_payment_id=pi, amount_minor=d.get("amount"),
                currency=(d.get("currency") or "").upper(),
            )
        ]


def build_provider() -> Optional[StripeProvider]:
    if not STRIPE_SECRET_KEY:
        return None
    livemode = _livemode_from_key(STRIPE_SECRET_KEY)
    if livemode is None:
        logger.error("STRIPE_SECRET_KEY is not an sk_/rk_ test or live key; Stripe disabled")
        return None
    return StripeProvider(
        STRIPE_SECRET_KEY, STRIPE_WEBHOOK_SECRET, livemode=livemode, automatic_tax=STRIPE_AUTOMATIC_TAX,
        methods_payment=STRIPE_CHECKOUT_METHODS_PAYMENT,
        methods_subscription=STRIPE_CHECKOUT_METHODS_SUBSCRIPTION,
        off_session_methods=STRIPE_OFF_SESSION_METHODS,
    )
