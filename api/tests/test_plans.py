"""Minutes plans: cost model, Stripe signature, wallet, routes and seeded plans."""

import hashlib
import hmac
import time
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from api.db import db_client
from api.db.models import (
    OrganizationModel,
    PlanModel,
    PlanPurchaseModel,
    PlanUsageModel,
    UserModel,
)
from api.routes import plans as plans_routes
from api.services.auth.depends import get_superuser, get_user
from api.services.plans import stripe_client, wallet
from api.services.plans.invoice_pdf import build_invoice_pdf
from api.services.plans.cost_model import (
    MIN_CHARGE_CENTS,
    MissingRate,
    estimate_cost,
    price_cents,
)

RATES = [
    dict(service_type="realtime", provider="openai_realtime", model="gpt-realtime-2.1-mini",
         input_usd_per_1m=10, output_usd_per_1m=20),
    dict(service_type="realtime", provider="openai_realtime", model="gpt-live-1", usd_per_minute=0.05),
    dict(service_type="llm", provider="openai", model="gpt-4.1-mini",
         input_usd_per_1m=0.4, output_usd_per_1m=1.6),
    dict(service_type="stt", provider="deepgram", model="nova-3-general", usd_per_minute=0.0077),
    dict(service_type="tts", provider="elevenlabs", model="eleven_flash_v2_5", usd_per_1m_chars=40),
    dict(service_type="telephony", provider="twilio", model="india_outbound_mobile", usd_per_minute=0.0496),
]
INDIA = {"provider": "twilio", "model": "india_outbound_mobile"}


# --------------------------------------------------------------------- cost model
def test_realtime_cost_includes_context_overhead_and_carrier():
    est = estimate_cost(
        {"mode": "realtime",
         "realtime": {"provider": "openai_realtime", "model": "gpt-realtime-2.1-mini"},
         "telephony": INDIA},
        RATES,
    )
    # 600 audio-in and 600 audio-out tokens: $0.006 + $0.012, +50% context = $0.027
    assert est.components[0].cost_per_minute == pytest.approx(0.027)
    assert est.cost_per_minute == pytest.approx(0.0766)
    # price = cost + 30%
    assert est.price_per_minute == pytest.approx(0.0766 * 1.3)
    assert est.profit_per_minute == pytest.approx(0.0766 * 0.3)


def test_cascade_cost_adds_llm_stt_and_tts():
    est = estimate_cost(
        {"mode": "cascade",
         "llm": {"provider": "openai", "model": "gpt-4.1-mini"},
         "stt": {"provider": "deepgram", "model": "nova-3-general"},
         "tts": {"provider": "elevenlabs", "model": "eleven_flash_v2_5"}},
        RATES,
    )
    # LLM 10000 in x $0.4/M + 200 out x $1.6/M = $0.00432; STT $0.0077; TTS 500 chars x $40/M = $0.02
    assert est.cost_per_minute == pytest.approx(0.00432 + 0.0077 + 0.02)
    assert {c.service_type for c in est.components} == {"llm", "stt", "tts"}


def test_flat_per_minute_realtime_product_and_web_calls_without_carrier():
    est = estimate_cost(
        {"mode": "realtime", "realtime": {"provider": "openai_realtime", "model": "gpt-live-1"}},
        RATES,
    )
    assert est.cost_per_minute == pytest.approx(0.05)


def test_assumptions_and_markup_can_be_changed():
    sel = {"mode": "realtime",
           "realtime": {"provider": "openai_realtime", "model": "gpt-live-1"}}
    est = estimate_cost(sel, RATES, {"markup_percent": 50})
    assert est.price_per_minute == pytest.approx(0.075)


def test_a_model_without_a_rate_is_reported_not_guessed():
    with pytest.raises(MissingRate):
        estimate_cost(
            {"mode": "realtime", "realtime": {"provider": "openai_realtime", "model": "nope"}},
            RATES,
        )
    with pytest.raises(MissingRate):
        estimate_cost({"mode": "cascade", "llm": {"provider": "openai", "model": "gpt-4.1-mini"}}, RATES)


def test_price_is_rounded_up_to_a_cent_and_never_below_the_stripe_minimum():
    assert price_cents(300, 0.09958) == 2988
    assert price_cents(1, 0.01) == MIN_CHARGE_CENTS


# ----------------------------------------------------------------- stripe signature
def _sign(payload: bytes, secret: str, ts: int) -> str:
    sig = hmac.new(secret.encode(), f"{ts}.".encode() + payload, hashlib.sha256).hexdigest()
    return f"t={ts},v1={sig}"


def test_webhook_signature_checks_secret_age_and_body():
    body = b'{"type":"checkout.session.completed"}'
    now = int(time.time())
    good = _sign(body, "whsec_x", now)
    assert stripe_client.verify_webhook_signature(body, good, secret="whsec_x")
    assert not stripe_client.verify_webhook_signature(body, good, secret="other")
    assert not stripe_client.verify_webhook_signature(body + b" ", good, secret="whsec_x")
    assert not stripe_client.verify_webhook_signature(
        body, _sign(body, "whsec_x", now - 3600), secret="whsec_x"
    )
    assert not stripe_client.verify_webhook_signature(body, None, secret="whsec_x")
    assert not stripe_client.verify_webhook_signature(body, good, secret="")


# -------------------------------------------------------------------- database
@pytest.fixture
async def org_and_user():
    suffix = uuid.uuid4().hex[:8]
    async with db_client.async_session() as session:
        user = UserModel(provider_id=f"plan-user-{suffix}", role="normal_user")
        org = OrganizationModel(provider_id=f"plan-org-{suffix}")
        session.add_all([user, org])
        await session.commit()
        await session.refresh(user)
        await session.refresh(org)
        ids = (org.id, user.id)
    yield ids
    async with db_client.async_session() as session:
        await session.execute(delete(PlanUsageModel).where(PlanUsageModel.organization_id == ids[0]))
        await session.execute(delete(PlanPurchaseModel).where(PlanPurchaseModel.organization_id == ids[0]))
        await session.execute(delete(OrganizationModel).where(OrganizationModel.id == ids[0]))
        await session.execute(delete(UserModel).where(UserModel.id == ids[1]))
        await session.commit()


def _plan(**over):
    base = dict(id=1, name="Starter", minutes=100, validity_days=30, price_usd_cents=1000)
    base.update(over)
    return base


async def _buy(org_id, user_id, session_id, **plan_over):
    await db_client.create_pending_purchase(
        organization_id=org_id, user_id=user_id, plan=_plan(id=None, **plan_over),
        stripe_session_id=session_id,
    )
    return await db_client.mark_purchase_paid(session_id, "pi_1")


async def test_minutes_are_credited_once_even_if_stripe_repeats_the_event(org_and_user):
    org_id, user_id = org_and_user
    sid = f"cs_{uuid.uuid4().hex}"
    await db_client.create_pending_purchase(
        organization_id=org_id, user_id=user_id, plan=_plan(id=None), stripe_session_id=sid
    )
    # Not paid yet: nothing to spend.
    assert (await db_client.get_wallet(org_id))["minutes_remaining"] == 0

    first, newly = await db_client.mark_purchase_paid(sid, "pi_1")
    again, newly_again = await db_client.mark_purchase_paid(sid, "pi_1")
    assert newly and not newly_again
    assert first["minutes_remaining"] == again["minutes_remaining"] == 100
    wallet_now = await db_client.get_wallet(org_id)
    assert wallet_now["has_purchased"] and wallet_now["minutes_remaining"] == 100
    assert wallet_now["next_expiry"] is not None


async def test_a_call_takes_its_minutes_once_and_the_soonest_expiring_plan_goes_first(org_and_user):
    org_id, user_id = org_and_user
    await _buy(org_id, user_id, f"cs_{uuid.uuid4().hex}", minutes=10, validity_days=10)
    await _buy(org_id, user_id, f"cs_{uuid.uuid4().hex}", minutes=50, validity_days=60)

    assert await db_client.deduct_usage(org_id, 9_000_001, 4.0) == 4.0
    # Reporting the same run again changes nothing.
    assert await db_client.deduct_usage(org_id, 9_000_001, 4.0) == 0.0
    by_name = sorted((await db_client.get_wallet(org_id))["active_purchases"], key=lambda p: p["minutes"])
    assert [p["minutes_remaining"] for p in by_name] == [6.0, 50.0]


async def test_a_long_call_only_takes_what_is_left_and_then_runs_are_blocked(org_and_user):
    org_id, user_id = org_and_user
    await _buy(org_id, user_id, f"cs_{uuid.uuid4().hex}", minutes=5)
    assert await wallet.plan_minutes_block_reason(org_id) is None

    assert await db_client.deduct_usage(org_id, 9_000_002, 8.0) == 5.0
    assert (await db_client.get_wallet(org_id))["minutes_remaining"] == 0
    assert await wallet.plan_minutes_block_reason(org_id) == wallet.PLAN_MINUTES_EXHAUSTED_MESSAGE


async def test_a_new_organization_must_buy_a_plan_before_calling(org_and_user):
    org_id, user_id = org_and_user
    assert await wallet.plan_minutes_block_reason(org_id) == wallet.PLAN_REQUIRED_MESSAGE
    # Super admins are never limited.
    assert await wallet.plan_minutes_block_reason(org_id, unlimited=True) is None
    # Buying a plan opens calling.
    await _buy(org_id, user_id, f"cs_{uuid.uuid4().hex}", minutes=5)
    assert await wallet.plan_minutes_block_reason(org_id) is None


async def test_a_plan_is_required_even_while_payments_are_not_set_up(org_and_user):
    org_id, _ = org_and_user
    with patch.object(stripe_client, "is_configured", return_value=False):
        assert await wallet.plan_minutes_block_reason(org_id) == wallet.PLAN_REQUIRED_MESSAGE


def test_the_person_calling_decides_whether_a_plan_is_needed():
    admin = SimpleNamespace(is_superuser=True)
    client = SimpleNamespace(is_superuser=False)
    assert wallet.call_is_unlimited(actor=admin, agent_owner=client)
    # A client needs a plan even on an agent a super admin made.
    assert not wallet.call_is_unlimited(actor=client, agent_owner=admin)
    # Inbound / campaign calls have no caller: the agent owner decides.
    assert wallet.call_is_unlimited(actor=None, agent_owner=admin)
    assert not wallet.call_is_unlimited(actor=None, agent_owner=client)


def test_only_a_real_super_admin_flag_makes_a_user_unlimited():
    assert wallet.is_unlimited_user(SimpleNamespace(is_superuser=True))
    assert not wallet.is_unlimited_user(SimpleNamespace(is_superuser=False))
    assert not wallet.is_unlimited_user(None)


async def test_a_super_admins_agent_does_not_spend_client_minutes():
    run = SimpleNamespace(
        mode="smallwebrtc", usage_info={"call_duration_seconds": 120},
        workflow=SimpleNamespace(organization_id=1, user=SimpleNamespace(is_superuser=True)),
    )
    with patch.object(wallet, "db_client") as dbc:
        dbc.get_workflow_run_by_id = AsyncMock(return_value=run)
        dbc.get_wallet = AsyncMock(return_value={"has_purchased": True})
        dbc.deduct_usage = AsyncMock()
        await wallet.deduct_completed_run(1)
        dbc.deduct_usage.assert_not_awaited()

        run.workflow.user = SimpleNamespace(is_superuser=False)
        dbc.deduct_usage.return_value = 2.0
        await wallet.deduct_completed_run(1)
        dbc.deduct_usage.assert_awaited_once_with(1, 1, 2.0)


async def test_a_completed_text_chat_spends_its_elapsed_minutes():
    run = SimpleNamespace(
        mode="textchat", usage_info={"call_duration_seconds": 90},
        workflow=SimpleNamespace(organization_id=1, user=SimpleNamespace(is_superuser=False)),
    )
    with patch.object(wallet, "db_client") as dbc:
        dbc.get_workflow_run_by_id = AsyncMock(return_value=run)
        dbc.get_wallet = AsyncMock(return_value={"has_purchased": True})
        dbc.deduct_usage = AsyncMock(return_value=1.5)
        await wallet.deduct_completed_run(1)
        dbc.deduct_usage.assert_awaited_once_with(1, 1, 1.5)


async def test_expired_minutes_cannot_be_used(org_and_user):
    org_id, user_id = org_and_user
    await _buy(org_id, user_id, f"cs_{uuid.uuid4().hex}", minutes=5)
    async with db_client.async_session() as session:
        from datetime import UTC, datetime, timedelta

        row = (await session.execute(
            PlanPurchaseModel.__table__.select().where(PlanPurchaseModel.organization_id == org_id)
        )).first()
        await session.execute(
            PlanPurchaseModel.__table__.update()
            .where(PlanPurchaseModel.id == row.id)
            .values(expires_at=datetime.now(UTC) - timedelta(days=1))
        )
        await session.commit()
    assert (await db_client.get_wallet(org_id))["minutes_remaining"] == 0
    assert await wallet.plan_minutes_block_reason(org_id) == wallet.PLAN_MINUTES_EXHAUSTED_MESSAGE


async def test_plan_with_buyers_is_hidden_not_deleted(org_and_user):
    org_id, user_id = org_and_user
    plan = await db_client.create_plan(
        dict(name=f"T{uuid.uuid4().hex[:6]}", minutes=10, validity_days=5, price_usd_cents=500,
             is_active=True, sort_order=99),
        None,
    )
    assert await db_client.delete_plan(plan["id"]) == "deleted"

    plan = await db_client.create_plan(
        dict(name=f"T{uuid.uuid4().hex[:6]}", minutes=10, validity_days=5, price_usd_cents=500,
             is_active=True, sort_order=99),
        None,
    )
    await db_client.create_pending_purchase(
        organization_id=org_id, user_id=user_id, plan=plan, stripe_session_id=f"cs_{uuid.uuid4().hex}"
    )
    assert await db_client.delete_plan(plan["id"]) == "deactivated"
    assert (await db_client.get_plan(plan["id"]))["is_active"] is False
    async with db_client.async_session() as session:
        await session.execute(delete(PlanPurchaseModel).where(PlanPurchaseModel.organization_id == org_id))
        await session.execute(delete(PlanModel).where(PlanModel.id == plan["id"]))
        await session.commit()


async def test_seeded_plans_price_at_cost_plus_thirty_percent():
    """The starter plans must really carry the 30% profit on the default stack."""
    rates = await db_client.list_provider_rates()
    est = estimate_cost(plans_routes.DEFAULT_SELECTION, rates)
    seeded = [p for p in await db_client.list_plans() if p["name"] in ("Starter", "Growth", "Pro")]
    assert len(seeded) == 3
    for p in seeded:
        assert p["price_usd_cents"] == price_cents(p["minutes"], est.price_per_minute)
        total_cost = p["minutes"] * est.cost_per_minute
        assert (p["price_usd"] - total_cost) / total_cost == pytest.approx(0.30, abs=0.001)


# ----------------------------------------------------------------------- routes
def _user(role="normal_user", org=1, superuser=False):
    return SimpleNamespace(id=1, email="b@x.com", role=role, is_superuser=superuser,
                           selected_organization_id=org)


def _app(user):
    app = FastAPI()
    app.include_router(plans_routes.router, prefix="/api/v1")
    app.dependency_overrides[get_user] = lambda: user
    return app


async def _http(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def test_only_super_admins_reach_pricing_and_plan_management():
    app = FastAPI()
    app.include_router(plans_routes.router, prefix="/api/v1")
    # Real get_superuser: a normal user is refused.
    app.dependency_overrides[get_user] = lambda: _user()
    from fastapi import HTTPException

    def deny():
        raise HTTPException(status_code=403, detail="no")

    app.dependency_overrides[get_superuser] = deny
    async with await _http(app) as http:
        assert (await http.get("/api/v1/plans/admin/overview")).status_code == 403
        assert (await http.post("/api/v1/plans/admin/estimate", json={"selection": {}})).status_code == 403
        assert (await http.get("/api/v1/plans/admin/purchases")).status_code == 403
        assert (await http.delete("/api/v1/plans/admin/plans/1")).status_code == 403


async def test_buyers_see_price_and_size_but_never_our_cost_or_margin():
    with patch.object(plans_routes, "db_client") as dbc:
        dbc.list_plans = AsyncMock(return_value=[dict(
            id=1, name="Starter", description=None, minutes=300, validity_days=30,
            price_usd=29.88, price_usd_cents=2988, price_per_minute_usd=0.0996,
            cost_per_minute_usd=0.0766, markup_percent=30.0, stack={"mode": "realtime"},
        )])
        async with await _http(_app(_user())) as http:
            body = (await http.get("/api/v1/plans")).json()
    plan = body["plans"][0]
    assert plan["price_usd"] == 29.88
    assert "cost_per_minute_usd" not in plan and "markup_percent" not in plan and "stack" not in plan


async def test_checkout_creates_a_pending_purchase_and_returns_the_stripe_url():
    plan = dict(id=2, name="Growth", minutes=1000, validity_days=30, price_usd_cents=9958, is_active=True)
    stripe = AsyncMock(return_value={"id": "cs_test_1", "url": "https://checkout.stripe.com/c/pay/cs_test_1"})
    with patch.object(plans_routes, "db_client") as dbc, \
            patch.object(plans_routes.stripe_client, "is_configured", return_value=True), \
            patch.object(plans_routes.stripe_client, "create_checkout_session", stripe):
        dbc.get_plan = AsyncMock(return_value=plan)
        dbc.create_pending_purchase = AsyncMock()
        async with await _http(_app(_user(org=5))) as http:
            res = await http.post("/api/v1/plans/2/checkout")
        assert res.status_code == 200
        assert res.json() == {"checkout_url": "https://checkout.stripe.com/c/pay/cs_test_1"}
        sent = stripe.call_args.kwargs
        assert sent["amount_cents"] == 9958 and sent["client_reference_id"] == "5"
        assert "{CHECKOUT_SESSION_ID}" in sent["success_url"]
        dbc.create_pending_purchase.assert_awaited_once()
        assert dbc.create_pending_purchase.call_args.kwargs["organization_id"] == 5


async def test_checkout_refuses_hidden_plans_and_missing_stripe_setup():
    with patch.object(plans_routes, "db_client") as dbc:
        dbc.get_plan = AsyncMock(return_value=dict(id=2, is_active=False))
        async with await _http(_app(_user())) as http:
            assert (await http.post("/api/v1/plans/2/checkout")).status_code == 404
        dbc.get_plan = AsyncMock(return_value=dict(
            id=2, name="x", minutes=1, validity_days=1, price_usd_cents=100, is_active=True))
        with patch.object(plans_routes.stripe_client, "is_configured", return_value=False):
            async with await _http(_app(_user())) as http:
                assert (await http.post("/api/v1/plans/2/checkout")).status_code == 503


async def test_webhook_rejects_bad_signatures_and_credits_paid_sessions_once():
    event = b'{"type":"checkout.session.completed","data":{"object":{"id":"cs_9","payment_status":"paid","payment_intent":"pi_9"}}}'
    secret = "whsec_test"
    app = FastAPI()
    app.include_router(plans_routes.router, prefix="/api/v1")
    with patch.object(stripe_client, "STRIPE_WEBHOOK_SECRET", secret), \
            patch.object(plans_routes, "db_client") as dbc:
        dbc.mark_purchase_paid = AsyncMock(return_value=({"id": 1}, True))
        async with await _http(app) as http:
            bad = await http.post("/api/v1/plans/stripe/webhook", content=event,
                                  headers={"stripe-signature": "t=1,v1=bad"})
            assert bad.status_code == 400
            dbc.mark_purchase_paid.assert_not_awaited()

            sig = _sign(event, secret, int(time.time()))
            ok = await http.post("/api/v1/plans/stripe/webhook", content=event,
                                 headers={"stripe-signature": sig})
            assert ok.status_code == 200
            dbc.mark_purchase_paid.assert_awaited_once()
            assert dbc.mark_purchase_paid.call_args.args[:2] == ("cs_9", "pi_9")


async def test_confirm_is_limited_to_the_buyers_own_organization():
    with patch.object(plans_routes, "db_client") as dbc:
        dbc.get_purchase_by_session = AsyncMock(return_value={"organization_id": 99, "status": "pending"})
        async with await _http(_app(_user(org=5))) as http:
            res = await http.post("/api/v1/plans/confirm", json={"session_id": "cs_1"})
    assert res.status_code == 404


async def test_confirm_credits_minutes_when_stripe_says_paid():
    with patch.object(plans_routes, "db_client") as dbc, \
            patch.object(plans_routes, "ledger_reads_enabled", AsyncMock(return_value=False)), \
            patch.object(wallet, "ledger_reads_enabled", AsyncMock(return_value=False)), \
            patch.object(wallet, "db_client", dbc), \
            patch.object(plans_routes.stripe_client, "retrieve_checkout_session",
                         AsyncMock(return_value={"id": "cs_1", "payment_status": "paid", "payment_intent": "pi_1"})):
        dbc.get_purchase_by_session = AsyncMock(return_value={"organization_id": 5, "status": "pending"})
        dbc.mark_purchase_paid = AsyncMock(return_value=({}, True))
        dbc.get_wallet = AsyncMock(return_value={"has_purchased": True, "minutes_remaining": 100})
        dbc.list_purchases = AsyncMock(return_value=[])
        async with await _http(_app(_user(org=5))) as http:
            res = await http.post("/api/v1/plans/confirm", json={"session_id": "cs_1"})
    assert res.status_code == 200 and res.json()["minutes_remaining"] == 100
    dbc.mark_purchase_paid.assert_awaited_once()
    assert dbc.mark_purchase_paid.call_args.args[:2] == ("cs_1", "pi_1")


# ------------------------------------------------------------ invoices and details
def _paid_purchase(**over):
    base = dict(
        id=12, organization_id=5, status="paid", invoice_number="INV-2026-000012",
        plan_name="Growth", minutes=1000.0, validity_days=30, amount_paid_cents=9958,
        currency="usd", customer_name="Asha Rao", customer_email="asha@x.com",
        payment_method="Visa **** 4242", payment_reference="pi_123",
        paid_at=None, expires_at=None,
    )
    base.update(over)
    return base


def test_invoice_pdf_is_a_valid_one_page_pdf_with_the_payment_details():
    import re
    from datetime import UTC, datetime, timedelta

    now = datetime(2026, 11, 24, tzinfo=UTC)
    pdf = build_invoice_pdf(dict(
        invoice_number="INV-2026-000012", paid_at=now, expires_at=now + timedelta(days=30),
        customer_name="Asha (Rao)", customer_email="asha@x.com", plan_name="Growth",
        minutes=1000, validity_days=30, amount_cents=9958, currency="usd",
        payment_method="Visa **** 4242", reference="pi_123",
    ))
    assert pdf.startswith(b"%PDF-1.4") and pdf.rstrip().endswith(b"%%EOF")
    # Every xref offset points at its object, and startxref at the table.
    start = int(re.search(rb"startxref\n(\d+)", pdf).group(1))
    assert pdf[start:start + 4] == b"xref"
    for number, offset in enumerate(re.findall(rb"(\d{10}) 00000 n ", pdf), start=1):
        assert pdf[int(offset):].startswith(f"{number} 0 obj".encode())
    for text in (b"INVOICE", b"INV-2026-000012", b"$99.58", b"Growth", b"24 Nov 2026", b"Visa **** 4242", b"pi_123"):
        assert text in pdf
    # Brackets in names are escaped so they cannot end the text early.
    assert rb"Asha \(Rao\)" in pdf


async def test_buyer_downloads_their_own_invoice_only():
    with patch.object(plans_routes, "db_client") as dbc:
        dbc.get_purchase = AsyncMock(return_value=_paid_purchase())
        async with await _http(_app(_user(org=5))) as http:
            ok = await http.get("/api/v1/plans/purchases/12/invoice")
            assert ok.status_code == 200
            assert ok.headers["content-type"] == "application/pdf"
            assert "invoice-INV-2026-000012.pdf" in ok.headers["content-disposition"]
            assert ok.content.startswith(b"%PDF")
        async with await _http(_app(_user(org=6))) as http:
            assert (await http.get("/api/v1/plans/purchases/12/invoice")).status_code == 404
            assert (await http.get("/api/v1/plans/purchases/12")).status_code == 404


async def test_super_admin_can_open_any_invoice_and_unpaid_ones_are_hidden():
    with patch.object(plans_routes, "db_client") as dbc:
        dbc.get_purchase = AsyncMock(return_value=_paid_purchase(organization_id=99))
        async with await _http(_app(_user(superuser=True, org=1))) as http:
            assert (await http.get("/api/v1/plans/purchases/12")).status_code == 200
        dbc.get_purchase = AsyncMock(return_value=_paid_purchase(status="pending"))
        async with await _http(_app(_user(org=5))) as http:
            assert (await http.get("/api/v1/plans/purchases/12")).status_code == 404


async def test_super_admins_are_unlimited_and_cannot_buy_a_plan():
    with patch.object(plans_routes, "db_client") as dbc:
        dbc.get_wallet = AsyncMock(return_value={"has_purchased": False, "minutes_remaining": 0})
        dbc.list_purchases = AsyncMock(return_value=[])
        async with await _http(_app(_user(superuser=True))) as http:
            assert (await http.get("/api/v1/plans/my-wallet")).json()["unlimited"] is True
            assert (await http.post("/api/v1/plans/1/checkout")).status_code == 400
        async with await _http(_app(_user())) as http:
            assert (await http.get("/api/v1/plans/my-wallet")).json()["unlimited"] is False


def test_card_and_receipt_are_read_from_the_stripe_session():
    details = stripe_client.payment_details({
        "amount_total": 9958, "currency": "USD",
        "customer_details": {"name": "Asha Rao", "email": "asha@x.com"},
        "payment_intent": {"id": "pi_1", "latest_charge": {
            "receipt_url": "https://pay.stripe.com/receipts/x",
            "payment_method_details": {"type": "card", "card": {"brand": "visa", "last4": "4242"}},
        }},
    })
    assert details == {
        "customer_name": "Asha Rao", "customer_email": "asha@x.com",
        "amount_paid_cents": 9958, "currency": "usd",
        "receipt_url": "https://pay.stripe.com/receipts/x", "payment_method": "Visa **** 4242",
    }
    # A webhook object has no charge: still fine.
    assert stripe_client.payment_details({"amount_total": 500}) == {"amount_paid_cents": 500}


async def test_paid_purchase_gets_an_invoice_number_and_keeps_payment_details(org_and_user):
    org_id, user_id = org_and_user
    sid = f"cs_{uuid.uuid4().hex}"
    await db_client.create_pending_purchase(
        organization_id=org_id, user_id=user_id, plan=_plan(id=None), stripe_session_id=sid,
        customer_name="Asha Rao", customer_email="asha@x.com",
    )
    paid, newly = await db_client.mark_purchase_paid(
        sid, "pi_77", {"payment_method": "Visa **** 4242", "receipt_url": "https://r"}
    )
    assert newly and paid["invoice_number"].startswith("INV-") and paid["invoice_number"].endswith(f"{paid['id']:06d}")
    assert paid["amount_paid_usd"] == 10.0 and paid["currency"] == "usd"
    assert (paid["customer_name"], paid["payment_method"], paid["payment_reference"]) == ("Asha Rao", "Visa **** 4242", "pi_77")
    # Repeating the event keeps the same invoice number.
    again, _ = await db_client.mark_purchase_paid(sid, "pi_77")
    assert again["invoice_number"] == paid["invoice_number"]


def test_invoice_carries_the_brand_logo_both_parties_and_nothing_left_owing():
    pdf = build_invoice_pdf(
        dict(
            invoice_number="INV-2026-000001", customer_name="Asha Rao",
            customer_address="12 MG Road\nBengaluru", plan_name="Starter", minutes=300,
            validity_days=30, amount_cents=2988,
        ),
        seller={"name": "42Voice", "address": "Line one|Line two", "email": "billing@x.com",
                "website": "42voice.com", "tax_id": "TAX-9"},
    )
    # Brand teal, blue and navy from the logo.
    for colour in (b"0.239 0.859 0.722", b"0.184 0.561 0.878", b"0.051 0.078 0.125"):
        assert colour in pdf
    for text in (b"(42)", b"(Voice)", b"FROM", b"BILL TO", b"12 MG Road", b"Bengaluru", b"Line one",
                 b"Line two", b"Tax ID: TAX-9", b"billing@x.com", b"RATE / MIN", b"$0.0996",
                 b"Amount due", b"$0.00 USD", b"PLAN TERMS", b"/Title (Invoice INV-2026-000001)"):
        assert text in pdf, text


def test_billing_address_is_read_from_stripe_as_printable_lines():
    details = stripe_client.payment_details({"customer_details": {"address": {
        "line1": "12 MG Road", "line2": None, "city": "Bengaluru", "state": "KA",
        "postal_code": "560001", "country": "IN"}}})
    assert details["customer_address"].splitlines() == ["12 MG Road", "Bengaluru, KA, 560001", "IN"]


# ------------------------------------------------------- blocked call notifications
@pytest.mark.parametrize(
    "run, channel",
    [
        (dict(mode="textchat"), "chat"),
        (dict(mode="smallwebrtc"), "web"),
        (dict(mode="twilio", campaign_id=3, call_type="outbound"), "campaign"),
        (dict(mode="twilio", campaign_id=None, call_type="inbound"), "inbound"),
        (dict(mode="twilio", campaign_id=None, call_type="outbound"), "outbound"),
    ],
)
def test_a_refused_call_is_labelled_by_how_it_was_made(run, channel):
    assert wallet._blocked_channel(SimpleNamespace(**run)) == channel


async def test_nothing_is_recorded_when_no_call_was_placed():
    with patch.object(wallet, "db_client") as dbc:
        dbc.record_blocked_call = AsyncMock()
        await wallet.record_blocked_call(
            organization_id=1, workflow=SimpleNamespace(), workflow_run_id=None, reason="x"
        )
        dbc.record_blocked_call.assert_not_awaited()


async def test_a_refused_inbound_call_keeps_the_callers_number():
    run = SimpleNamespace(
        mode="twilio", campaign_id=None, call_type="inbound",
        initial_context={"caller_number": "+919999999999", "called_number": "+1555"},
    )
    agent = SimpleNamespace(id=8, user_id=4, name="Front desk")
    with patch.object(wallet, "db_client") as dbc:
        dbc.get_workflow_run_by_id = AsyncMock(return_value=run)
        dbc.record_blocked_call = AsyncMock()
        await wallet.record_blocked_call(
            organization_id=2, workflow=agent, workflow_run_id=5, reason="No plan"
        )
        assert dbc.record_blocked_call.call_args.kwargs == dict(
            organization_id=2, agent_owner_id=4, workflow_id=8, workflow_name="Front desk",
            channel="inbound", phone_number="+919999999999", reason="No plan",
        )


async def test_repeated_refusals_are_counted_once_and_scoped_to_the_owner(org_and_user):
    org_id, user_id = org_and_user
    call = dict(
        organization_id=org_id, agent_owner_id=user_id, workflow_id=8,
        workflow_name="Front desk", channel="inbound", phone_number="+91999", reason="No plan",
    )
    await db_client.record_blocked_call(**call)
    await db_client.record_blocked_call(**call)
    rows = await db_client.list_blocked_calls(org_id)
    assert [(r["count"], r["channel"]) for r in rows] == [(2, "inbound")]
    assert await db_client.list_blocked_calls(org_id, agent_owner_id=user_id + 999) == []


async def test_a_client_only_asks_for_their_own_agents_blocked_calls():
    from api.services.auth import scope as auth_scope

    # Org 5 is a partner org: the legacy layout where clients see only their own.
    partner_org = SimpleNamespace(org_type="partner")
    with patch.object(plans_routes, "db_client") as dbc, patch.object(
        auth_scope.db_client, "get_organization_by_id", AsyncMock(return_value=partner_org)
    ):
        dbc.list_blocked_calls = AsyncMock(return_value=[])
        async with await _http(_app(_user(role="normal_user", org=5))) as http:
            assert (await http.get("/api/v1/plans/blocked-calls")).json() == {"calls": []}
        dbc.list_blocked_calls.assert_awaited_with(5, agent_owner_id=1)
        async with await _http(_app(_user(role="partner_admin", org=5))) as http:
            await http.get("/api/v1/plans/blocked-calls")
        dbc.list_blocked_calls.assert_awaited_with(5, agent_owner_id=None)
