"""Stripe adapter tests: no network, httpx.MockTransport."""

import hashlib
import hmac
import json
from types import SimpleNamespace as NS
from urllib.parse import parse_qsl

import httpx
import pytest

from api.services.billing.providers import stripe as sm
from api.services.billing.providers.base import InvalidSignature, ReturnUrls

NOW = 1_800_000_000
WHSEC = "whsec_test"
URLS = ReturnUrls("https://app/billing?order=1", "https://app/billing?checkout=cancelled")


def make(routes=None, *, livemode=False, tax=False):
    """routes: {"METHOD /path": json | (status, json)}; every call is recorded."""
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = dict(parse_qsl(req.content.decode())) if req.content else {}
        calls.append(NS(method=req.method, path=req.url.path.removeprefix("/v1"), body=body,
                        query=dict(req.url.params), headers=req.headers))
        hit = (routes or {}).get(f"{req.method} {calls[-1].path}")
        if hit is None:
            return httpx.Response(404, json={"error": {"code": "resource_missing", "message": "nope"}})
        status, data = hit if isinstance(hit, tuple) else (200, hit)
        return httpx.Response(status, json=data)

    p = sm.StripeProvider(
        "sk_live_x" if livemode else "sk_test_x", WHSEC, livemode=livemode, automatic_tax=tax,
        transport=httpx.MockTransport(handler), now=lambda: NOW,
    )
    return p, calls


def sign(body: bytes, ts=NOW, secret=WHSEC):
    mac = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={ts},v1={mac}"


def event(type_, obj, livemode=False, eid="evt_1"):
    return {"id": eid, "type": type_, "livemode": livemode, "created": NOW, "data": {"object": obj}}


async def norm(p, type_, obj, **kw):
    body = json.dumps(event(type_, obj, **kw)).encode()
    raw = p.verify_webhook({"Stripe-Signature": sign(body)}, body)
    return await p.normalize(raw)


PAY = NS(id="11111111-1111-1111-1111-111111111111")
PLAN = NS(id=3, name="Pack", kind="pack", interval="one_time")
SUBPLAN = NS(id=4, name="Pro", kind="subscription", interval="month")
PRICE = NS(id=7, currency="USD", amount_minor=1000, provider_price_id=None, provider_livemode=None)


# ------------------------------------------------------------- configuration
def test_build_provider(monkeypatch):
    monkeypatch.setattr(sm, "STRIPE_SECRET_KEY", "")
    assert sm.build_provider() is None
    monkeypatch.setattr(sm, "STRIPE_SECRET_KEY", "sk_test_abc")
    assert sm.build_provider().livemode is False
    monkeypatch.setattr(sm, "STRIPE_SECRET_KEY", "rk_live_abc")
    assert sm.build_provider().livemode is True
    monkeypatch.setattr(sm, "STRIPE_SECRET_KEY", "garbage")
    assert sm.build_provider() is None


# ---------------------------------------------------------------- signature
def test_signature_valid_and_fields():
    body = json.dumps(event("invoice.paid", {"id": "in_1"}, livemode=True)).encode()
    p, _ = make()
    raw = p.verify_webhook({"stripe-signature": sign(body)}, body)  # header case-insensitive
    assert (raw.event_id, raw.type, raw.livemode) == ("evt_1", "invoice.paid", True)
    assert raw.occurred_at.timestamp() == NOW


def test_signature_accepts_rolled_secret_and_ignores_v0_and_debug():
    body = b'{"id":"e","type":"t","livemode":false,"created":1,"data":{"object":{}}}'
    good = sign(body).split(",v1=")[1]
    hdr = f"t={NOW},v1={'0' * 64},v1={good},v0={'1' * 64},secret=whsec_xx,payload=abcd"
    make()[0].verify_webhook({"Stripe-Signature": hdr}, body)
    with pytest.raises(InvalidSignature):  # a v0-only header never authenticates
        make()[0].verify_webhook({"Stripe-Signature": f"t={NOW},v0={good}"}, body)


@pytest.mark.parametrize("hdr", ["", "garbage", "t=abc,v1=00", f"t={NOW}", None])
def test_signature_malformed(hdr):
    with pytest.raises(InvalidSignature):
        make()[0].verify_webhook({"Stripe-Signature": hdr} if hdr is not None else {}, b"{}")


def test_signature_bad_secret_and_tampered_body():
    body = b'{"id":"e","type":"t","livemode":false,"created":1,"data":{"object":{}}}'
    p, _ = make()
    with pytest.raises(InvalidSignature):
        p.verify_webhook({"Stripe-Signature": sign(body, secret="whsec_other")}, body)
    with pytest.raises(InvalidSignature):
        p.verify_webhook({"Stripe-Signature": sign(body)}, body + b" ")


def test_signature_timestamp_tolerance():
    body = b'{"id":"e","type":"t","livemode":false,"created":1,"data":{"object":{}}}'
    p, _ = make()
    p.verify_webhook({"Stripe-Signature": sign(body, NOW - 300)}, body)  # edge ok
    for ts in (NOW - 301, NOW + 301):
        with pytest.raises(InvalidSignature):
            p.verify_webhook({"Stripe-Signature": sign(body, ts)}, body)


def test_signature_without_secret_rejects():
    p, _ = make()
    p._whsec = ""
    with pytest.raises(InvalidSignature):
        p.verify_webhook({"Stripe-Signature": sign(b"{}")}, b"{}")


# ----------------------------------------------------------------- checkout
CS = {"POST /checkout/sessions": {"id": "cs_1", "url": "https://checkout.stripe.com/c/1"}}


async def test_checkout_pack_params_and_headers():
    p, calls = make({**CS, "POST /prices": {"id": "price_1"}})
    out = await p.create_checkout(payment=PAY, plan=PLAN, plan_price=PRICE, customer_id="cus_1", return_urls=URLS)
    assert (out.provider_checkout_id, out.url) == ("cs_1", "https://checkout.stripe.com/c/1")
    price_req, req = calls
    assert price_req.body["unit_amount"] == "1000" and price_req.body["currency"] == "usd"
    assert "recurring[interval]" not in price_req.body
    b = req.body
    assert b["mode"] == "payment" and b["customer"] == "cus_1"
    assert b["client_reference_id"] == b["metadata[order_id]"] == str(PAY.id)
    assert b["line_items[0][price]"] == "price_1" and b["line_items[0][quantity]"] == "1"
    assert "payment_intent_data[setup_future_usage]" not in b  # would hide PayPal
    assert b["payment_method_options[card][setup_future_usage]"] == "off_session"
    assert b["invoice_creation[enabled]"] == "true"
    assert b["invoice_creation[invoice_data][metadata][kind]"] == "pack"
    assert b["billing_address_collection"] == "required" and b["customer_update[address]"] == "auto"
    assert b["tax_id_collection[enabled]"] == "true" and b["automatic_tax[enabled]"] == "false"
    assert b["success_url"] == URLS.success_url and b["cancel_url"] == URLS.cancel_url
    # dynamic payment methods: never a static list
    assert not [k for k in b if k.startswith("payment_method_types")]
    assert req.headers["Stripe-Version"] == sm.STRIPE_API_VERSION
    assert req.headers["Idempotency-Key"] == f"checkout-{PAY.id}"
    assert req.headers["Authorization"] == "Bearer sk_test_x"


async def test_checkout_subscription_params():
    p, calls = make({**CS, "POST /prices": {"id": "price_2"}}, tax=True)
    await p.create_subscription_checkout(payment=PAY, plan=SUBPLAN, plan_price=PRICE, customer_id="cus_1", return_urls=URLS)
    assert calls[0].body["recurring[interval]"] == "month"
    b = calls[1].body
    assert b["mode"] == "subscription" and b["subscription_data[metadata][order_id]"] == str(PAY.id)
    assert b["automatic_tax[enabled]"] == "true"
    assert "invoice_creation[enabled]" not in b and "payment_intent_data[setup_future_usage]" not in b


async def test_checkout_setup_params():
    p, calls = make(CS)
    await p.create_setup_checkout(payment=PAY, customer_id="cus_1", currency="GBP", return_urls=URLS)
    b = calls[0].body
    assert b["mode"] == "setup" and b["currency"] == "gbp"
    assert b["setup_intent_data[metadata][order_id]"] == str(PAY.id)
    assert "line_items[0][price]" not in b and "invoice_creation[enabled]" not in b
    assert "automatic_tax[enabled]" not in b


# --------------------------------------------------------- mode / re-creation
async def test_price_reused_only_in_same_mode():
    same = NS(**{**PRICE.__dict__, "provider_price_id": "price_old", "provider_livemode": False})
    p, calls = make({"GET /prices/price_old": {"id": "price_old", "active": True}})
    assert await p.ensure_price(plan=PLAN, plan_price=same) == "price_old"
    assert [c.method for c in calls] == ["GET"]

    # same stored id, but the adapter is live: created fresh, no GET of the old id
    p, calls = make({"POST /prices": {"id": "price_live"}}, livemode=True)
    assert await p.ensure_price(plan=PLAN, plan_price=same) == "price_live"
    assert [c.method for c in calls] == ["POST"]
    assert calls[0].headers["Authorization"] == "Bearer sk_live_x"
    assert calls[0].headers["Idempotency-Key"] == "price-7-1-price_old"


async def test_price_recreated_when_gone_at_stripe():
    stale = NS(**{**PRICE.__dict__, "provider_price_id": "price_gone", "provider_livemode": False})
    p, calls = make({"POST /prices": {"id": "price_new"}})  # GET -> 404 resource_missing
    assert await p.ensure_price(plan=PLAN, plan_price=stale) == "price_new"
    assert [c.method for c in calls] == ["GET", "POST"]


async def test_customer_reused_or_recreated():
    acct = NS(organization_id=5, provider_customer_id="cus_old", livemode=False)
    p, calls = make({"GET /customers/cus_old": {"id": "cus_old"}})
    assert await p.ensure_customer(account=acct, email="a@b.c", name="A") == "cus_old"
    assert len(calls) == 1

    p, calls = make({"POST /customers": {"id": "cus_live"}}, livemode=True)  # key swapped to live
    assert await p.ensure_customer(account=acct, email="a@b.c", name="A") == "cus_live"
    assert [c.method for c in calls] == ["POST"] and calls[0].body["metadata[organization_id]"] == "5"

    p, calls = make({"GET /customers/cus_old": {"id": "cus_old", "deleted": True}, "POST /customers": {"id": "cus_n"}})
    assert await p.ensure_customer(account=acct, email="a@b.c", name=None) == "cus_n"


# ------------------------------------------------------ other outbound calls
async def test_cancel_default_detach():
    p, calls = make({
        "POST /subscriptions/sub_1": {}, "POST /customers/cus_1": {}, "POST /payment_methods/pm_1/detach": {},
    })
    await p.set_cancel_at_period_end("sub_1", True)
    assert calls[-1].body == {"cancel_at_period_end": "true"}
    await p.set_cancel_at_period_end("sub_1", False)
    assert calls[-1].body == {"cancel_at_period_end": "false"}
    await p.set_default_payment_method(customer_id="cus_1", provider_pm_id="pm_1", provider_subscription_id="sub_1")
    assert calls[-2].body == {"invoice_settings[default_payment_method]": "pm_1"}
    assert calls[-1].body == {"default_payment_method": "pm_1"}
    await p.detach_payment_method("pm_1")
    assert calls[-1].path == "/payment_methods/pm_1/detach"


OFF = {
    "POST /invoices": {"id": "in_9"}, "POST /invoiceitems": {"id": "ii_1"},
    "POST /invoices/in_9/finalize": {"id": "in_9"},
}


async def test_charge_off_session_succeeds():
    p, calls = make({**OFF, "POST /invoices/in_9/pay": {"id": "in_9", "status": "paid"}}, tax=True)
    res = await p.charge_off_session(payment=PAY, plan_price=PRICE, customer_id="cus_1", provider_pm_id="pm_1")
    assert (res.status, res.provider_invoice_id) == ("succeeded", "in_9")
    inv, item, fin, pay = calls
    assert inv.body["metadata[kind]"] == "auto_topup" and inv.body["metadata[order_id]"] == str(PAY.id)
    assert inv.body["collection_method"] == "charge_automatically" and inv.body["automatic_tax[enabled]"] == "true"
    assert inv.body["pending_invoice_items_behavior"] == "exclude"
    assert item.body["amount"] == "1000" and item.body["invoice"] == "in_9" and item.body["currency"] == "usd"
    assert pay.body == {"payment_method": "pm_1", "off_session": "true"}
    assert {c.headers["Idempotency-Key"] for c in calls} == {f"topup-{PAY.id}-{s}" for s in ("invoice", "item", "finalize", "pay")}


async def test_charge_off_session_needs_3ds_and_declines():
    err = (402, {"error": {"code": "authentication_required", "message": "3ds"}})
    p, _ = make({**OFF, "POST /invoices/in_9/pay": err, "GET /invoices/in_9": {"hosted_invoice_url": "https://inv/h"}})
    res = await p.charge_off_session(payment=PAY, plan_price=PRICE, customer_id="c", provider_pm_id="pm")
    assert (res.status, res.action_url) == ("requires_action", "https://inv/h")

    decl = (402, {"error": {"code": "card_declined", "decline_code": "insufficient_funds", "message": "x"}})
    p, _ = make({**OFF, "POST /invoices/in_9/pay": decl})
    res = await p.charge_off_session(payment=PAY, plan_price=PRICE, customer_id="c", provider_pm_id="pm")
    assert (res.status, res.failure_code) == ("failed", "insufficient_funds")

    p, _ = make({**OFF, "POST /invoices/in_9/pay": (500, {"error": {"message": "boom"}})})
    with pytest.raises(sm.StripeError):  # server errors propagate so the job retries
        await p.charge_off_session(payment=PAY, plan_price=PRICE, customer_id="c", provider_pm_id="pm")


# ---------------------------------------------------------------- normalize
CARD_PM = {"id": "pm_1", "type": "card", "card": {"brand": "visa", "last4": "4242", "exp_month": 1,
                                                  "exp_year": 2030, "fingerprint": "fp", "country": "GB"}}
OID = "11111111-1111-1111-1111-111111111111"


async def test_unknown_event_ignored():
    assert await norm(make()[0], "customer.created", {"id": "cus_1"}) == []


async def test_session_completed_payment():
    p, _ = make({"GET /payment_intents/pi_1": {"id": "pi_1", "payment_method": CARD_PM},
                 "GET /invoices/in_1": {"hosted_invoice_url": "https://inv/h"}})
    s = {"id": "cs_1", "mode": "payment", "payment_status": "paid", "metadata": {"order_id": OID}, "customer": "cus_1",
         "payment_intent": "pi_1", "invoice": "in_1", "amount_total": 1200, "currency": "usd",
         "total_details": {"amount_tax": 200}}
    ok, saved = await norm(p, "checkout.session.completed", s)
    assert ok.type == "payment.succeeded" and ok.order_id == OID
    assert (ok.amount_minor, ok.tax_minor, ok.currency) == (1200, 200, "USD")
    assert (ok.provider_payment_id, ok.provider_invoice_id, ok.invoice_url) == ("pi_1", "in_1", "https://inv/h")
    assert ok.provider_customer_id == "cus_1" and ok.livemode is False and ok.occurred_at.tzinfo
    assert ok.payment_method["last4"] == "4242"
    assert saved.type == "payment_method.saved" and saved.payment_method["provider_pm_id"] == "pm_1"
    assert saved.payment_method["default"] is False

    # async method not yet paid -> nothing; the async_payment_succeeded event completes it
    assert await norm(p, "checkout.session.completed", {**s, "payment_status": "unpaid"}) == []
    again = await norm(p, "checkout.session.async_payment_succeeded", s)
    assert again[0].type == "payment.succeeded"


async def test_session_completed_paypal_pm_summary():
    pm = {"id": "pm_pp", "type": "paypal", "paypal": {"country": "DE"}}
    p, _ = make({"GET /payment_intents/pi_1": {"payment_method": pm}})
    s = {"mode": "payment", "payment_status": "paid", "client_reference_id": OID, "payment_intent": "pi_1",
         "amount_total": 500, "currency": "eur"}
    ev = (await norm(p, "checkout.session.completed", s))[1]
    assert ev.order_id == OID  # falls back to client_reference_id
    assert ev.payment_method["type"] == "paypal" and ev.payment_method["country"] == "DE"


SUB = {"id": "sub_1", "customer": "cus_1", "status": "active", "cancel_at_period_end": False,
       "metadata": {"order_id": OID}, "default_payment_method": CARD_PM,
       "items": {"data": [{"current_period_start": NOW, "current_period_end": NOW + 2592000}]}}


async def test_session_completed_subscription():
    p, _ = make({"GET /subscriptions/sub_1": SUB})
    s = {"mode": "subscription", "metadata": {"order_id": OID}, "customer": "cus_1", "subscription": "sub_1"}
    upd, saved = await norm(p, "checkout.session.completed", s)
    assert upd.type == "subscription.updated" and upd.order_id == OID and upd.provider_subscription_id == "sub_1"
    assert upd.status == "active" and upd.cancel_at_period_end is False
    assert upd.period_end.timestamp() == NOW + 2592000 and upd.period_start.tzinfo
    assert saved.type == "payment_method.saved"


async def test_session_completed_setup_sets_default():
    p, _ = make({"GET /setup_intents/seti_1": {"payment_method": CARD_PM}})
    s = {"mode": "setup", "metadata": {"order_id": OID}, "customer": "cus_1", "setup_intent": "seti_1"}
    (ev,) = await norm(p, "checkout.session.completed", s)
    assert ev.type == "payment_method.saved" and ev.payment_method["default"] is True and ev.order_id == OID


async def test_session_failed_and_expired():
    p, _ = make()
    s = {"metadata": {"order_id": OID}, "customer": "cus_1"}
    (a,) = await norm(p, "checkout.session.async_payment_failed", s)
    (b,) = await norm(p, "checkout.session.expired", s)
    assert (a.type, a.order_id, a.failure_code) == ("payment.failed", OID, "async_payment_failed")
    assert (b.type, b.failure_code) == ("payment.failed", "checkout_expired")


INV_SUB = {
    "id": "in_s", "customer": "cus_1", "currency": "usd", "amount_paid": 1200, "billing_reason": "subscription_create",
    "hosted_invoice_url": "https://inv/s", "total_taxes": [{"amount": 200, "tax_behavior": "exclusive"},
                                                           {"amount": 50, "tax_behavior": "inclusive"}],
    "parent": {"type": "subscription_details",
               "subscription_details": {"subscription": "sub_1", "metadata": {"order_id": OID}}},
    "lines": {"data": [{"period": {"start": NOW, "end": NOW + 100}}]},
}
PAYMENTS = {"GET /invoices/in_s": {"payments": {"data": [{"payment": {"type": "payment_intent", "payment_intent": "pi_s"}}]}},
            "GET /payment_intents/pi_s": {"payment_method": CARD_PM}}


async def test_invoice_paid_subscription_first_and_renewal():
    p, calls = make(PAYMENTS)
    (ev,) = await norm(p, "invoice.paid", INV_SUB)
    assert ev.type == "subscription.renewed" and ev.order_id == OID
    assert (ev.provider_subscription_id, ev.provider_invoice_id, ev.provider_payment_id) == ("sub_1", "in_s", "pi_s")
    assert (ev.amount_minor, ev.tax_minor, ev.currency) == (1200, 200, "USD")  # inclusive tax not added
    assert ev.period_end.timestamp() == NOW + 100 and ev.invoice_url == "https://inv/s"
    assert any(c.query.get("expand[0]") == "payments" for c in calls)  # PI looked up via invoice.payments

    (renewal,) = await norm(p, "invoice.paid", {**INV_SUB, "billing_reason": "subscription_cycle"})
    assert renewal.order_id is None  # a renewal is its own payment, not the first order


async def test_invoice_paid_legacy_payload_shape():
    p, _ = make({"GET /payment_intents/pi_l": {"payment_method": CARD_PM}})
    inv = {"id": "in_l", "subscription": "sub_l", "payment_intent": "pi_l", "amount_paid": 100, "currency": "usd",
           "billing_reason": "subscription_cycle", "lines": {"data": []}}
    (ev,) = await norm(p, "invoice.paid", inv)
    assert ev.provider_subscription_id == "sub_l" and ev.provider_payment_id == "pi_l"


async def test_invoice_paid_topup_and_pack():
    p, _ = make(PAYMENTS)
    top = {"id": "in_s", "customer": "cus_1", "currency": "usd", "amount_paid": 1000, "metadata": {"order_id": OID, "kind": "auto_topup"}}
    (ev,) = await norm(p, "invoice.paid", top)
    assert ev.type == "payment.succeeded" and ev.order_id == OID and ev.provider_payment_id == "pi_s"
    pack = {"id": "in_p", "amount_paid": 1000, "currency": "usd", "metadata": {"order_id": OID, "kind": "pack"}}
    assert await norm(p, "invoice.paid", pack) == []


async def test_invoice_payment_failed():
    p, _ = make({**PAYMENTS, "GET /payment_intents/pi_s": {"last_payment_error": {"code": "card_declined", "decline_code": "do_not_honor"}}})
    (ev,) = await norm(p, "invoice.payment_failed", {**INV_SUB, "attempt_count": 2})
    assert (ev.type, ev.provider_subscription_id, ev.attempt) == ("subscription.past_due", "sub_1", 2)
    top = {"id": "in_s", "customer": "cus_1", "metadata": {"order_id": OID, "kind": "auto_topup"}}
    (ev,) = await norm(p, "invoice.payment_failed", top)
    assert (ev.type, ev.order_id, ev.failure_code) == ("payment.failed", OID, "do_not_honor")
    assert await norm(p, "invoice.payment_failed", {"id": "in_x", "metadata": {}}) == []


async def test_invoice_action_required():
    p, _ = make()
    top = {"id": "in_t", "customer": "cus_1", "hosted_invoice_url": "https://inv/h", "metadata": {"order_id": OID}}
    (ev,) = await norm(p, "invoice.payment_action_required", top)
    assert (ev.type, ev.order_id, ev.action_url, ev.provider_invoice_id) == ("payment.action_required", OID, "https://inv/h", "in_t")
    (ev,) = await norm(p, "invoice.payment_action_required", INV_SUB)
    assert ev.provider_subscription_id == "sub_1"


async def test_subscription_updated_deleted_and_status_map():
    p, _ = make()
    (ev,) = await norm(p, "customer.subscription.updated", {**SUB, "cancel_at_period_end": True, "status": "unpaid"})
    assert (ev.type, ev.status, ev.cancel_at_period_end, ev.order_id) == ("subscription.updated", "past_due", True, OID)
    (ev,) = await norm(p, "customer.subscription.updated", {**SUB, "status": "trialing"})
    assert ev.status == "active"
    (ev,) = await norm(p, "customer.subscription.updated", {**SUB, "status": "incomplete_expired"})
    assert ev.status == "canceled"
    (ev,) = await norm(p, "customer.subscription.deleted", SUB)
    assert (ev.type, ev.provider_subscription_id) == ("subscription.canceled", "sub_1")


async def test_payment_method_events():
    p, _ = make()
    (ev,) = await norm(p, "payment_method.detached", {"id": "pm_1", "customer": None})
    assert ev.type == "payment_method.removed" and ev.payment_method == {"provider_pm_id": "pm_1"}
    for t in ("payment_method.updated", "payment_method.automatically_updated"):
        (ev,) = await norm(p, t, {**CARD_PM, "customer": "cus_1"})
        assert ev.type == "payment_method.saved" and ev.payment_method["exp_year"] == 2030
        assert ev.payment_method["default"] is False and ev.provider_customer_id == "cus_1"


async def test_charge_refunded_one_event_per_succeeded_refund():
    p, calls = make({"GET /refunds": {"data": [
        {"id": "re_1", "amount": 300, "currency": "usd", "status": "succeeded"},
        {"id": "re_2", "amount": 200, "currency": "usd", "status": "succeeded"},
        {"id": "re_3", "amount": 100, "currency": "usd", "status": "pending"},
    ]}})
    evs = await norm(p, "charge.refunded", {"id": "ch_1", "payment_intent": "pi_1", "customer": "cus_1"})
    assert [(e.type, e.provider_refund_id, e.amount_minor, e.provider_payment_id) for e in evs] == [
        ("refund.succeeded", "re_1", 300, "pi_1"), ("refund.succeeded", "re_2", 200, "pi_1")]
    assert calls[0].query["charge"] == "ch_1"


async def test_dispute_created():
    p, _ = make({"GET /charges/ch_1": {"payment_intent": "pi_9"}})
    (ev,) = await norm(p, "charge.dispute.created", {"id": "dp_1", "payment_intent": "pi_1", "amount": 900, "currency": "usd"})
    assert (ev.type, ev.provider_payment_id, ev.amount_minor) == ("dispute.opened", "pi_1", 900)
    (ev,) = await norm(p, "charge.dispute.created", {"id": "dp_1", "charge": "ch_1", "amount": 900, "currency": "usd"})
    assert ev.provider_payment_id == "pi_9"


async def test_livemode_stamped_from_event():
    p, _ = make(livemode=True)
    (ev,) = await norm(p, "customer.subscription.deleted", SUB, livemode=True)
    assert ev.livemode is True and p.livemode is True
