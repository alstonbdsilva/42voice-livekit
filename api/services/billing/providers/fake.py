"""In-memory provider for tests (billing-design.md 3). No network.

Webhook body: JSON {"id", "type", "livemode", "occurred_at", "events": [...]}
where each item is NormalizedEvent kwargs (datetimes as ISO strings).
Signature: hex HMAC-SHA256 of the raw body in header `X-Fake-Signature`.
"""

import hashlib
import hmac
import json
import uuid
from dataclasses import fields
from datetime import datetime
from typing import Mapping, Optional

from api.services.billing.providers.base import (
    ChargeResult,
    CheckoutSession,
    InvalidSignature,
    NormalizedEvent,
    RawEvent,
)

_DT_FIELDS = {"occurred_at", "period_start", "period_end"}
_NE_FIELDS = {f.name for f in fields(NormalizedEvent)}


def _dt(value):
    return datetime.fromisoformat(value) if isinstance(value, str) else value


class FakeProvider:
    supports_off_session = True

    def __init__(self, code: str = "fake", livemode: bool = False, secret: str = "fake-secret"):
        self.code = code
        self.livemode = livemode
        self.secret = secret.encode()
        self.calls: list[tuple] = []

    def sign(self, body: bytes) -> str:
        return hmac.new(self.secret, body, hashlib.sha256).hexdigest()

    def verify_webhook(self, headers: Mapping[str, str], body: bytes) -> RawEvent:
        given = headers.get("x-fake-signature") or ""
        if not hmac.compare_digest(given, self.sign(body)):
            raise InvalidSignature()
        data = json.loads(body)
        return RawEvent(
            provider=self.code,
            event_id=data["id"],
            livemode=bool(data.get("livemode", False)),
            type=data["type"],
            occurred_at=_dt(data.get("occurred_at")),
            payload=data,
        )

    async def normalize(self, raw: RawEvent) -> list[NormalizedEvent]:
        out = []
        for item in raw.payload.get("events", []):
            kw = {k: (_dt(v) if k in _DT_FIELDS else v) for k, v in item.items() if k in _NE_FIELDS}
            kw.setdefault("provider", raw.provider)
            kw.setdefault("provider_event_id", raw.event_id)
            kw.setdefault("livemode", raw.livemode)
            kw.setdefault("occurred_at", raw.occurred_at)
            out.append(NormalizedEvent(**kw))
        return out

    # Outbound calls only record themselves.
    def _id(self, prefix: str) -> str:
        return f"{prefix}_{uuid.uuid4().hex[:12]}"

    async def ensure_customer(self, *, account, email: str, name: Optional[str]) -> str:
        self.calls.append(("ensure_customer", email))
        return account.provider_customer_id or self._id("cus")

    async def ensure_price(self, *, plan, plan_price) -> str:
        self.calls.append(("ensure_price", plan_price.id))
        return plan_price.provider_price_id or self._id("price")

    async def create_checkout(self, *, payment, plan, plan_price, customer_id, return_urls):
        self.calls.append(("create_checkout", str(payment.id)))
        return CheckoutSession(self._id("cs"), f"https://fake.test/checkout/{payment.id}")

    async def create_subscription_checkout(self, *, payment, plan, plan_price, customer_id, return_urls):
        self.calls.append(("create_subscription_checkout", str(payment.id)))
        return CheckoutSession(self._id("cs"), f"https://fake.test/checkout/{payment.id}")

    async def create_setup_checkout(self, *, payment, customer_id, currency, return_urls):
        self.calls.append(("create_setup_checkout", str(payment.id)))
        return CheckoutSession(self._id("cs"), f"https://fake.test/setup/{payment.id}")

    async def set_cancel_at_period_end(self, provider_subscription_id: str, cancel: bool) -> None:
        self.calls.append(("set_cancel_at_period_end", provider_subscription_id, cancel))

    async def cancel_subscription_now(self, provider_subscription_id: str) -> None:
        self.calls.append(("cancel_subscription_now", provider_subscription_id))

    async def set_default_payment_method(self, *, customer_id, provider_pm_id, provider_subscription_id):
        self.calls.append(("set_default_payment_method", provider_pm_id))

    async def detach_payment_method(self, provider_pm_id: str) -> None:
        self.calls.append(("detach_payment_method", provider_pm_id))

    async def charge_off_session(self, *, payment, plan_price, customer_id, provider_pm_id):
        self.calls.append(("charge_off_session", str(payment.id)))
        return ChargeResult(status="processing", provider_invoice_id=self._id("in"))
