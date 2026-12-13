"""Auto top-up, auto-topup settings and invoices (billing slice 12): real Postgres, fake provider."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

import api.routes.billing as billing_mod
import api.routes.billing_payments as pay_mod
import api.services.billing.access as access_mod
import api.services.billing.checkout as checkout_mod
import api.services.billing.emails as emails_mod
import api.services.billing.events as events_mod
import api.services.billing.invoices as invoices_mod
import api.services.billing.topup as topup_mod
from api.db.db_client import DBClient
from api.db.models import PlanModel
from api.services.auth.depends import get_user
from api.services.billing.providers import base
from api.services.billing.providers.base import ChargeResult, NormalizedEvent
from api.services.billing.providers.fake import FakeProvider


@pytest.fixture
async def db(test_engine, monkeypatch):
    client = DBClient()
    for mod in (billing_mod, pay_mod, access_mod, checkout_mod, emails_mod, events_mod, invoices_mod, topup_mod):
        monkeypatch.setattr(mod, "db_client", client)
    yield client
    await client.engine.dispose()


@pytest.fixture
def sent(monkeypatch):
    out = []

    async def rec(to, subject, body, **kw):
        out.append((subject, body))

    async def rcpt(org_id):
        return "owner@x.test"

    async def ok(*a, **k):
        return True

    monkeypatch.setattr(emails_mod.email_service, "send_email", rec)
    monkeypatch.setattr(emails_mod, "_recipient", rcpt)
    monkeypatch.setattr(emails_mod.rate_limiter, "acquire_token", ok)
    return out


class Prov(FakeProvider):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.result = ChargeResult(status="processing", provider_invoice_id="in_1")

    async def charge_off_session(self, *, payment, plan_price, customer_id, provider_pm_id):
        self.calls.append(("charge_off_session", str(payment.id)))
        await asyncio.sleep(0.05)
        return self.result


@pytest.fixture
def stripe():
    p = Prov(code="stripe")
    base.register_provider(p)
    yield p
    base._instances.pop("stripe", None)


async def _plan(db, kind="pack", prices=(("USD", 1000),)):
    async with db.async_session() as s:
        p = PlanModel(
            name="P", minutes=60, price_usd_cents=1000, kind=kind,
            interval="one_time" if kind == "pack" else "month",
        )
        s.add(p)
        await s.flush()
        pid = p.id
        await s.commit()
    await db.set_plan_prices(pid, [{"currency": c, "amount_minor": a} for c, a in prices])
    return {c: (await db.get_active_plan_price(pid, c)).id for c, _ in prices}


async def _org(db, *, minutes=5, enabled=True, cap=None, country="US", currency="USD"):
    """(org_id, admin, price_id) with a card, customer id and low balance."""
    tag = uuid.uuid4().hex[:10]
    admin, _ = await db.get_or_create_user_by_provider_id(f"adm-{tag}")
    org, _ = await db.get_or_create_organization_by_provider_id(f"org-{tag}", admin.id)
    async with db.async_session() as s:
        await s.execute(
            text("UPDATE organizations SET created_by_user_id = :u WHERE id = :o"),
            {"u": admin.id, "o": org.id},
        )
        await s.commit()
    prices = await _plan(db, prices=((currency, 1000),))
    pm = await db.upsert_payment_method(
        org.id, "stripe", f"pm_{tag}", livemode=False, type="card", brand="visa", last4="4242"
    )
    await db.update_billing_account(
        org.id, country=country, currency=currency, provider_customer_id="cus_1",
        auto_topup_enabled=enabled, auto_topup_threshold_minutes=10,
        auto_topup_plan_price_id=prices[currency], auto_topup_monthly_cap=cap,
    )
    await db.set_default_payment_method(org.id, pm.id)
    if minutes:
        await db.grant_minutes(
            org.id, minutes, "pack", f"k-{tag}", datetime.now(UTC) + timedelta(days=30)
        )
    user = SimpleNamespace(
        id=admin.id, selected_organization_id=org.id, is_superuser=False,
        role="normal_user", email="owner@x.test",
    )
    return org.id, user, prices[currency]


def _charges(stripe):
    return [c for c in stripe.calls if c[0] == "charge_off_session"]


async def _topups(db, org):
    return [p for p in await db.list_payments(org) if p.kind == "auto_topup"]


async def test_ten_concurrent_checks_charge_once(db, stripe, sent):
    org, _, _ = await _org(db)
    outcomes = await asyncio.gather(*[topup_mod.run_auto_topup(org) for _ in range(10)])
    assert outcomes.count("charged") == 1
    assert len(_charges(stripe)) == 1
    assert len(await _topups(db, org)) == 1


async def test_above_threshold_no_charge(db, stripe, sent):
    org, _, _ = await _org(db, minutes=50)
    assert await topup_mod.run_auto_topup(org) == "above_threshold"
    assert not _charges(stripe)


async def test_requires_action_emails_and_blocks_second_charge(db, stripe, sent):
    stripe.result = ChargeResult(
        status="requires_action", provider_invoice_id="in_2", action_url="https://pay.test/in_2"
    )
    org, _, _ = await _org(db)
    assert await topup_mod.run_auto_topup(org) == "action_required"
    assert await topup_mod.run_auto_topup(org) == "in_flight"
    assert len(_charges(stripe)) == 1
    assert len(sent) == 1 and "https://pay.test/in_2" in sent[0][1]
    (p,) = await _topups(db, org)
    assert p.status == "requires_action" and p.invoice_url == "https://pay.test/in_2"


async def test_cap_reached_no_charge(db, stripe, sent):
    org, _, _ = await _org(db, cap=1)
    await db.create_payment(
        org, provider="stripe", livemode=False, kind="auto_topup", amount_minor=1000,
        currency="USD", status="succeeded",
    )
    assert await topup_mod.run_auto_topup(org) == "cap"
    assert not _charges(stripe)


async def test_two_failures_disable(db, stripe, sent):
    stripe.result = ChargeResult(status="failed", failure_code="card_declined")
    org, _, _ = await _org(db)
    assert await topup_mod.run_auto_topup(org) == "failed"
    assert (await db.get_billing_account(org)).auto_topup_enabled
    assert await topup_mod.run_auto_topup(org) == "failed"
    acct = await db.get_billing_account(org)
    assert acct.auto_topup_failures == 2 and not acct.auto_topup_enabled
    assert await topup_mod.run_auto_topup(org) == "off"
    assert len(_charges(stripe)) == 2


def _client(user):
    app = FastAPI()
    app.include_router(pay_mod.router)
    app.include_router(billing_mod.router)
    app.dependency_overrides[get_user] = lambda: user
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_put_auto_topup_saves_and_returns_state(db, stripe, sent):
    org, user, price = await _org(db, enabled=False)
    async with _client(user) as c:
        r = await c.put(
            "/billing/auto-topup",
            json={"enabled": True, "threshold_minutes": 15, "plan_price_id": price, "monthly_cap": 3},
        )
        assert r.status_code == 200, r.text
        assert r.json()["auto_topup"] == {
            "supported": True, "enabled": True, "threshold_minutes": 15.0,
            "plan_price_id": price, "monthly_cap": 3,
        }
        r = await c.put("/billing/auto-topup", json={"enabled": False})
        assert r.json()["auto_topup"]["enabled"] is False


async def test_put_auto_topup_errors(db, stripe, sent):
    org, user, price = await _org(db, enabled=False)
    sub_price = (await _plan(db, kind="subscription"))["USD"]
    body = {"enabled": True, "threshold_minutes": 10, "plan_price_id": price, "monthly_cap": None}
    async with _client(user) as c:
        for bad, code in (
            ({**body, "plan_price_id": sub_price}, "invalid_plan_price"),
            ({**body, "plan_price_id": 99999999}, "invalid_plan_price"),
            ({**body, "threshold_minutes": 0}, "invalid_threshold"),
            ({**body, "monthly_cap": 0}, "invalid_monthly_cap"),
        ):
            r = await c.put("/billing/auto-topup", json=bad)
            assert (r.status_code, r.json()["detail"]["code"]) == (422, code)
        async with db.async_session() as s:
            await s.execute(
                text("UPDATE billing_accounts SET default_payment_method_id = NULL WHERE organization_id = :o"),
                {"o": org},
            )
            await s.commit()
        r = await c.put("/billing/auto-topup", json=body)
        assert (r.status_code, r.json()["detail"]["code"]) == (409, "no_default_payment_method")


async def test_put_auto_topup_razorpay_not_supported(db, sent):
    org, user, price = await _org(db, enabled=False, country="IN", currency="INR")
    async with _client(user) as c:
        r = await c.put(
            "/billing/auto-topup",
            json={"enabled": True, "threshold_minutes": 10, "plan_price_id": price, "monthly_cap": None},
        )
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "not_supported")


async def test_put_auto_topup_needs_billing_admin(db, stripe, sent):
    org, user, price = await _org(db, enabled=False)
    other = SimpleNamespace(
        id=user.id + 10_000, selected_organization_id=org, is_superuser=False,
        role="normal_user", email="m@x.test",
    )
    async with _client(other) as c:
        r = await c.put("/billing/auto-topup", json={"enabled": False})
    assert r.status_code == 403


async def _paid(db, org, **kw):
    return await db.create_payment(
        org, provider="stripe", livemode=False, kind="pack", amount_minor=1000, currency="USD",
        status="succeeded", paid_at=datetime.now(UTC), invoice_number="INV-1", **kw,
    )


async def test_invoices_are_org_scoped(db, stripe, sent):
    org, user, _ = await _org(db)
    org2, user2, _ = await _org(db)
    mine = await _paid(db, org)
    theirs = await _paid(db, org2)
    await db.create_payment(org, provider="stripe", livemode=False, kind="pack", amount_minor=5, currency="USD")
    async with _client(user) as c:
        r = await c.get("/billing/invoices")
        assert [i["payment_id"] for i in r.json()] == [str(mine.id)]
        assert r.json()[0]["invoice_number"] == "INV-1"
        assert (await c.get(f"/billing/invoices/{theirs.id}/pdf")).status_code == 404
        assert (await c.get("/billing/invoices/not-a-uuid/pdf")).status_code == 404
        pdf = await c.get(f"/billing/invoices/{mine.id}/pdf")
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")


async def test_invoice_pdf_redirects_to_hosted_invoice(db, stripe, sent):
    org, user, _ = await _org(db)
    p = await _paid(db, org, invoice_url="https://stripe.test/inv/1")
    async with _client(user) as c:
        r = await c.get(f"/billing/invoices/{p.id}/pdf", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "https://stripe.test/inv/1"


async def test_notify_emails_dunning_and_canceled_and_swallows_errors(db, stripe, sent, monkeypatch):
    org, _, price = await _org(db)
    plan_price = await db.get_plan_price(price)
    sub = await db.upsert_subscription(
        org, f"sub_{uuid.uuid4().hex}", plan_id=plan_price.plan_id, plan_price_id=plan_price.id,
        provider="stripe", livemode=False, status="past_due",
    )
    now = datetime.now(UTC)

    def ev(t, **kw):
        return NormalizedEvent(
            type=t, provider="stripe", provider_event_id="e", occurred_at=now, livemode=False,
            provider_subscription_id=sub.provider_subscription_id, **kw,
        )

    await events_mod._notify([ev("subscription.past_due", attempt=2), ev("subscription.canceled")])
    assert [s for s, _ in sent] == [
        "Your 42Voice subscription payment failed",
        "Your 42Voice subscription was canceled",
    ]
    assert "attempt 2" in sent[0][1]

    async def boom(*a, **k):
        raise RuntimeError("smtp down")

    monkeypatch.setattr(emails_mod.email_service, "send_email", boom)
    await events_mod._notify([ev("subscription.canceled")])  # must not raise
