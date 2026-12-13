"""Razorpay adapter (billing slice 11). No DB, no network: HTTP is httpx.MockTransport."""

import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest

from api import constants
from api.services.billing.providers import razorpay as rzp
from api.services.billing.providers.base import InvalidSignature, ReturnUrls

SECRET = "whsec"
OID = str(uuid.uuid4())


def make(handler=None):
    t = httpx.MockTransport(handler) if handler else None
    return rzp.RazorpayProvider("rzp_test_abc", "sekret", SECRET, transport=t)


def signed(body: dict):
    raw = json.dumps(body).encode()
    sig = hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()
    return {"X-Razorpay-Signature": sig, "X-Razorpay-Event-Id": "evt_1"}, raw


async def norm(p, body):
    h, raw = signed(body)
    return await p.normalize(p.verify_webhook(h, raw))


def pay(**kw):
    base = {"id": "pay_1", "amount": 49900, "currency": "INR", "method": "upi", "notes": [], "tax": 12}
    return {**base, **kw}


def test_not_configured_returns_none(monkeypatch):
    monkeypatch.setattr(constants, "RAZORPAY_KEY_ID", "")
    assert rzp.build_provider() is None
    monkeypatch.setattr(constants, "RAZORPAY_KEY_ID", "rzp_live_x")
    monkeypatch.setattr(constants, "RAZORPAY_KEY_SECRET", "s")
    monkeypatch.setattr(constants, "RAZORPAY_WEBHOOK_SECRET", "w")
    p = rzp.build_provider()
    assert p.livemode and not p.supports_off_session


def test_signature_valid_and_bad():
    p = make()
    h, raw = signed({"event": "payment.captured", "created_at": 1767225600, "payload": {}})
    r = p.verify_webhook(h, raw)
    assert (r.event_id, r.type, r.livemode) == ("evt_1", "payment.captured", False)
    assert r.occurred_at == datetime(2026, 1, 1, tzinfo=UTC)
    assert p.verify_webhook({k.lower(): v for k, v in h.items()}, raw).event_id == "evt_1"
    with pytest.raises(InvalidSignature):
        p.verify_webhook({**h, "X-Razorpay-Signature": "00"}, raw)
    with pytest.raises(InvalidSignature):
        p.verify_webhook({"X-Razorpay-Event-Id": "e"}, raw)
    with pytest.raises(InvalidSignature):
        p.verify_webhook({"X-Razorpay-Signature": h["X-Razorpay-Signature"]}, raw)  # no event id
    with pytest.raises(InvalidSignature):
        p.verify_webhook(h, raw + b" ")


async def test_normalize_payment_link_paid():
    body = {"event": "payment_link.paid", "created_at": 1767225600, "payload": {
        "payment": {"entity": pay(method="card", card={"network": "Visa", "last4": "0153"})},
        "payment_link": {"entity": {"id": "plink_1", "reference_id": OID, "notes": {"order_id": OID}}},
    }}
    (e,) = await norm(make(), body)
    assert (e.type, e.order_id, e.provider_payment_id) == ("payment.succeeded", OID, "pay_1")
    assert (e.amount_minor, e.tax_minor, e.currency) == (49900, 0, "INR")
    assert e.payment_method == {"type": "card", "brand": "Visa", "last4": "0153"}
    # no notes on the link: falls back to reference_id
    body["payload"]["payment_link"]["entity"]["notes"] = None
    assert (await norm(make(), body))[0].order_id == OID


async def test_normalize_captured_and_failed():
    p = make()
    cap = lambda n: {"event": "payment.captured", "created_at": 1, "payload": {"payment": {"entity": pay(notes=n)}}}
    assert await norm(p, cap([])) == []  # payment-link payments come via payment_link.paid
    assert (await norm(p, cap({"order_id": OID})))[0].order_id == OID
    fail = lambda n: {"event": "payment.failed", "created_at": 1, "payload": {"payment": {"entity": pay(
        notes=n, error_code="BAD_REQUEST_ERROR")}}}
    assert await norm(p, fail([])) == []
    (e,) = await norm(p, fail({"order_id": OID}))
    assert (e.type, e.order_id, e.failure_code) == ("payment.failed", OID, "BAD_REQUEST_ERROR")


async def test_normalize_refund():
    body = {"event": "refund.processed", "created_at": 1, "payload": {
        "refund": {"entity": {"id": "rfnd_1", "payment_id": "pay_1", "amount": 10000, "currency": "INR", "notes": []}},
        "payment": {"entity": {"id": "pay_1", "captured": True}}}}
    (e,) = await norm(make(), body)
    assert (e.type, e.provider_refund_id, e.provider_payment_id, e.amount_minor) == (
        "refund.succeeded", "rfnd_1", "pay_1", 10000)
    body["payload"]["payment"]["entity"]["captured"] = False
    assert await norm(make(), body) == []
    assert await norm(make(), {"event": "refund.created", "created_at": 1, "payload": {}}) == []


async def test_checkout_params():
    seen = {}

    def handler(req: httpx.Request):
        seen.update(path=req.url.path, body=json.loads(req.content), auth=req.headers["authorization"])
        return httpx.Response(200, json={"id": "plink_1", "short_url": "https://rzp.io/x"})

    payment = SimpleNamespace(id=uuid.UUID(OID))
    s = await make(handler).create_checkout(
        payment=payment, plan=SimpleNamespace(name="Pack 500"),
        plan_price=SimpleNamespace(currency="INR", amount_minor=49900), customer_id="",
        return_urls=ReturnUrls("https://app/billing?order=1", "https://app/c"),
    )
    assert (s.provider_checkout_id, s.url) == ("plink_1", "https://rzp.io/x")
    b = seen["body"]
    assert seen["path"] == "/v1/payment_links" and seen["auth"].startswith("Basic ")
    assert (b["amount"], b["currency"], b["reference_id"]) == (49900, "INR", OID)
    assert b["notes"] == {"order_id": OID}
    assert (b["callback_url"], b["callback_method"]) == ("https://app/billing?order=1", "get")


async def test_checkout_rejects_non_inr():
    with pytest.raises(rzp.RazorpayError):
        await make().create_checkout(
            payment=SimpleNamespace(id=uuid.uuid4()), plan=SimpleNamespace(name="x"),
            plan_price=SimpleNamespace(currency="USD", amount_minor=1), customer_id="",
            return_urls=ReturnUrls("a", "b"))


async def test_subscription_features_refused():
    p = make()
    for call in (
        p.create_subscription_checkout(payment=None, plan=None, plan_price=None, customer_id="", return_urls=None),
        p.create_setup_checkout(payment=None, customer_id="", currency="INR", return_urls=None),
        p.set_cancel_at_period_end("sub_1", True),
        p.charge_off_session(payment=None, plan_price=None, customer_id="", provider_pm_id="x"),
    ):
        with pytest.raises(rzp.RazorpayNotSupported) as ei:
            await call
        assert ei.value.code == "not_supported"
