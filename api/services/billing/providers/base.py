"""Payment provider protocol, event dataclasses and the provider lookup
(billing-design.md 3.1, 3.2).

Adapters (slice 9 `stripe.py`, slice 11 `razorpay.py`) live next to this file
and expose `build_provider() -> PaymentProvider | None` (None = not configured).
"""

import importlib
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Mapping, Optional, Protocol


class InvalidSignature(Exception):
    """verify_webhook: the body is not signed by the configured secret."""


class UnknownProvider(Exception):
    pass


@dataclass
class ReturnUrls:
    success_url: str
    cancel_url: str


@dataclass
class CheckoutSession:
    provider_checkout_id: str
    url: str


@dataclass
class ChargeResult:
    status: str  # succeeded | processing | requires_action | failed
    provider_payment_id: Optional[str] = None
    provider_invoice_id: Optional[str] = None
    action_url: Optional[str] = None
    failure_code: Optional[str] = None


@dataclass
class RawEvent:
    """A verified, not yet interpreted webhook. Stored as one
    provider_webhook_events row; rebuilt from that row by the ARQ job."""

    provider: str
    event_id: str  # dedupe key (Stripe event id, Razorpay x-razorpay-event-id)
    livemode: bool
    type: str
    occurred_at: Optional[datetime]
    payload: dict


@dataclass
class NormalizedEvent:
    """One gateway-neutral fact (3.2). Amounts are minor units.

    For `refund.succeeded`, `amount_minor` is THIS refund's amount (not the
    charge's cumulative refunded total) and `provider_refund_id` is required.
    `status` / `cancel_at_period_end` are for `subscription.updated`.
    `payment_method` keys: provider_pm_id, type, brand, last4, exp_month,
    exp_year, fingerprint, country, default (bool: make it the account default).
    `payment.succeeded` / `subscription.renewed` must carry `payment_method`
    with the card's issuing `country` when the gateway knows it: arbitrage
    rule 2 (6.4) reads it from the success event only.
    A `payment_method.saved` carrying the order id of a `setup` payment
    finishes that payment (status succeeded, no money, no grant).
    """

    type: str
    provider: str
    provider_event_id: str
    occurred_at: datetime
    livemode: bool
    order_id: Optional[str] = None  # our payments.id from gateway metadata
    provider_customer_id: Optional[str] = None
    provider_payment_id: Optional[str] = None
    provider_subscription_id: Optional[str] = None
    provider_invoice_id: Optional[str] = None
    provider_refund_id: Optional[str] = None
    amount_minor: Optional[int] = None
    tax_minor: Optional[int] = None
    currency: Optional[str] = None
    period_start: Optional[datetime] = None
    period_end: Optional[datetime] = None
    status: Optional[str] = None
    cancel_at_period_end: Optional[bool] = None
    payment_method: Optional[dict[str, Any]] = field(default=None)
    failure_code: Optional[str] = None
    attempt: Optional[int] = None
    action_url: Optional[str] = None
    invoice_url: Optional[str] = None


class PaymentProvider(Protocol):
    code: str
    livemode: bool
    supports_off_session: bool

    async def ensure_customer(self, *, account, email: str, name: Optional[str]) -> str: ...
    async def ensure_price(self, *, plan, plan_price) -> str: ...
    async def create_checkout(
        self, *, payment, plan, plan_price, customer_id: str, return_urls: ReturnUrls
    ) -> CheckoutSession: ...
    async def create_subscription_checkout(
        self, *, payment, plan, plan_price, customer_id: str, return_urls: ReturnUrls
    ) -> CheckoutSession: ...
    async def create_setup_checkout(
        self, *, payment, customer_id: str, currency: str, return_urls: ReturnUrls
    ) -> CheckoutSession: ...
    async def set_cancel_at_period_end(self, provider_subscription_id: str, cancel: bool) -> None: ...
    async def cancel_subscription_now(self, provider_subscription_id: str) -> None: ...
    async def set_default_payment_method(
        self, *, customer_id: str, provider_pm_id: str, provider_subscription_id: Optional[str]
    ) -> None: ...
    async def detach_payment_method(self, provider_pm_id: str) -> None: ...
    async def charge_off_session(
        self, *, payment, plan_price, customer_id: str, provider_pm_id: str
    ) -> ChargeResult: ...
    def verify_webhook(self, headers: Mapping[str, str], body: bytes) -> RawEvent: ...  # raises InvalidSignature
    async def normalize(self, raw: RawEvent) -> list[NormalizedEvent]: ...


PROVIDER_MODULES = {
    "stripe": "api.services.billing.providers.stripe",
    "razorpay": "api.services.billing.providers.razorpay",
}
_instances: dict[str, PaymentProvider] = {}


def register_provider(provider: PaymentProvider) -> None:
    """Install an instance directly (tests use the fake provider this way)."""
    _instances[provider.code] = provider


def get_provider(code: str) -> Optional[PaymentProvider]:
    """The configured adapter, None if not configured; UnknownProvider if
    `code` is not a gateway we support."""
    if code in _instances:
        return _instances[code]
    if code not in PROVIDER_MODULES:
        raise UnknownProvider(code)
    try:
        module = importlib.import_module(PROVIDER_MODULES[code])
    except ModuleNotFoundError:
        return None  # adapter not built yet
    provider = module.build_provider()
    if provider is not None:
        _instances[code] = provider
    return provider
