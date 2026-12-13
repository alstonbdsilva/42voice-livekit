"""Super admin finance figures: run cost estimate, monthly summary and access."""

import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient

from api.db import db_client
from api.db.models import (
    OrganizationModel,
    UserModel,
    WorkflowModel,
    WorkflowRunModel,
)
from api.routes import plans as plans_routes
from api.services.auth.depends import get_superuser
from api.services.plans import finance


def rate(service, provider, model, **prices):
    return dict(service_type=service, provider=provider, model=model, **prices)


RATES = [
    rate("llm", "openai", "gpt-4.1-mini", input_usd_per_1m=0.4, output_usd_per_1m=1.6),
    rate("stt", "deepgram", "nova-3-general", usd_per_minute=0.0077),
    rate("tts", "deepgram", "aura-2", usd_per_1m_chars=30),
    rate("realtime", "openai_realtime", "gpt-realtime-2.1-mini",
         input_usd_per_1m=10, output_usd_per_1m=20, cached_input_usd_per_1m=0.3,
         text_input_usd_per_1m=0.6, text_cached_input_usd_per_1m=0.06,
         text_output_usd_per_1m=2.4),
    rate("realtime", "openai_realtime", "gpt-live-1", usd_per_minute=0.05),
    rate("telephony", "twilio", "india_outbound_mobile", usd_per_minute=0.0496),
    rate("telephony", "twilio", "us_inbound_local", usd_per_minute=0.0085),
]


def run(**over):
    base = dict(
        mode="twilio",
        call_type="outbound",
        phone_number="+919876543210",
        caller_number=None,
        called_number=None,
        runtime_configuration={
            "llm_provider": "openai", "llm_model": "gpt-4.1-mini",
            "stt_provider": "deepgram", "stt_model": "nova-3-general",
            "tts_provider": "deepgram", "tts_model": "aura-2-helena-en",
        },
        usage_info={
            "call_duration_seconds": 90,
            "llm": {"OpenAILLMService#0|||gpt-4.1-mini-2025-04-14": {
                "prompt_tokens": 10000, "completion_tokens": 200}},
            "tts": {"DeepgramTTSService#0|||aura-2-helena-en": 1000},
            "stt": {},
        },
    )
    base.update(over)
    return base


def test_a_call_costs_its_usage_times_the_rate_card():
    cost, unpriced, _ = finance.run_cost(run(), RATES)
    assert unpriced == set()
    assert cost["llm"] == pytest.approx(0.00432)
    assert cost["tts"] == pytest.approx(0.03)
    assert cost["stt"] == pytest.approx(1.5 * 0.0077)
    # 90 seconds is billed as two carrier minutes.
    assert cost["telephony"] == pytest.approx(2 * 0.0496)


def test_web_calls_have_no_carrier_cost_and_inbound_uses_our_number():
    cost, unpriced, _ = finance.run_cost(run(mode="smallwebrtc"), RATES)
    assert "telephony" not in cost and unpriced == set()
    cost, _, _ = finance.run_cost(
        run(call_type="inbound", caller_number="+919999999999", called_number="+14155550123"),
        RATES,
    )
    assert cost["telephony"] == pytest.approx(2 * 0.0085)


def test_realtime_is_priced_by_tokens_or_by_the_minute():
    config = {"realtime_provider": "openai_realtime", "realtime_model": "gpt-realtime-2.1-mini"}
    usage = {"call_duration_seconds": 60, "llm": {"S#0|||gpt-realtime-2.1-mini": {
        "prompt_tokens": 600, "completion_tokens": 600}}}
    cost, unpriced, _ = finance.run_cost(
        run(mode="webrtc", runtime_configuration=config, usage_info=usage), RATES
    )
    assert cost == {"realtime": pytest.approx(0.018)} and unpriced == set()

    config = {**config, "realtime_model": "gpt-live-1"}
    cost, _, _ = finance.run_cost(
        run(mode="webrtc", runtime_configuration=config,
            usage_info={"call_duration_seconds": 120}), RATES
    )
    assert cost == {"realtime": pytest.approx(0.10)}


def test_audio_text_and_cached_tokens_are_priced_apart():
    config = {"realtime_provider": "openai_realtime", "realtime_model": "gpt-realtime-2.1-mini"}
    tokens = {
        "prompt_tokens": 45208, "completion_tokens": 8672,
        "input_audio_tokens": 14397, "output_audio_tokens": 4777,
        "cache_read_input_tokens": 28608, "cache_read_input_audio_tokens": 9024,
    }
    call = run(mode="webrtc", runtime_configuration=config,
               usage_info={"call_duration_seconds": 212,
                           "llm": {"S#0|||gpt-realtime-2.1-mini": tokens}})
    cost, _, unrecorded = finance.run_cost(call, RATES)
    expected = (
        (14397 - 9024) * 10 + 9024 * 0.3          # audio in, cached audio
        + (30811 - 19584) * 0.6 + 19584 * 0.06    # text in, cached text
        + 4777 * 20 + (8672 - 4777) * 2.4         # audio out, text out
    ) / 1_000_000
    assert cost["realtime"] == pytest.approx(expected)
    assert unrecorded is False


def test_a_realtime_call_that_reported_no_tokens_is_not_a_missing_price():
    config = {"realtime_provider": "openai_realtime", "realtime_model": "gpt-realtime-2.1-mini"}
    call = run(mode="webrtc", runtime_configuration=config,
               usage_info={"call_duration_seconds": 67, "llm": {}})
    assert finance.run_cost(call, RATES) == ({}, set(), True)


def test_usage_without_a_rate_is_reported_not_counted_as_free():
    cost, unpriced, _ = finance.run_cost(
        run(mode="exotel", runtime_configuration={
            "llm_provider": "groq", "llm_model": "gpt-4.1-mini",
            "stt_provider": "x", "stt_model": "y", "tts_provider": "z", "tts_model": "t"}),
        RATES,
    )
    assert cost == {}
    assert unpriced == {
        "llm: groq / gpt-4.1-mini-2025-04-14",
        "stt: x / y",
        "tts: z / aura-2-helena-en",
        "telephony: exotel / outbound",
    }


def test_periods_start_on_the_first_of_a_month_across_years():
    now = datetime(2026, 2, 15, tzinfo=UTC)
    assert finance.month_start(now, 0) == datetime(2026, 2, 1, tzinfo=UTC)
    assert finance.month_start(now, 2) == datetime(2025, 12, 1, tzinfo=UTC)


async def test_summary_adds_sales_and_costs_by_month_and_partner():
    now = datetime(2026, 11, 27, tzinfo=UTC)
    sales = [
        dict(organization_id=3, plan_name="Starter", amount_cents=2988,
             paid_at=datetime(2026, 11, 2, tzinfo=UTC)),
        # The period before: only used for the change figure.
        dict(organization_id=3, plan_name="Starter", amount_cents=1494,
             paid_at=datetime(2026, 7, 2, tzinfo=UTC)),
    ]

    async def runs(since):
        yield {**run(mode="smallwebrtc"), "organization_id": 3,
               "created_at": datetime(2026, 11, 3, tzinfo=UTC)}

    with patch.object(finance, "db_client") as dbc:
        dbc.list_provider_rates = AsyncMock(return_value=RATES)
        dbc.finance_sales = AsyncMock(return_value=sales)
        dbc.get_billing_setting = AsyncMock(return_value=None)
        dbc.finance_runs = runs
        dbc.finance_minutes = AsyncMock(return_value={"sold": 300.0, "used": 1.5, "unused": 298.5})
        dbc.finance_organization_names = AsyncMock(return_value={3: "Casa"})
        dbc.finance_recent_purchases = AsyncMock(return_value=[])
        out = await finance.finance_summary(3, now=now)

    assert [m["month"] for m in out["monthly"]] == ["2026-09", "2026-10", "2026-11"]
    assert out["totals"]["revenue"] == 29.88
    assert out["totals"]["revenue_change_percent"] == 100.0
    assert out["totals"]["cost_change_percent"] is None
    assert out["monthly"][0]["margin_percent"] is None
    assert out["organizations"][0]["name"] == "Casa"
    assert out["organizations"][0]["minutes_used"] == 1.5
    assert out["by_plan"] == [{"plan": "Starter", "revenue": 29.88, "sales": 1}]
    assert {c["service"] for c in out["cost_by_service"]} == {"llm", "stt", "tts"}


async def _get(url, superuser=True):
    app = FastAPI()
    app.include_router(plans_routes.router, prefix="/api/v1")

    def user():
        if not superuser:
            raise HTTPException(status_code=403, detail="no")
        return object()

    app.dependency_overrides[get_superuser] = user
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as http:
        return await http.get(url)


async def test_only_a_super_admin_can_ask_and_only_for_offered_periods():
    with patch.object(plans_routes, "finance_summary", AsyncMock(return_value={"months": 6})) as summary:
        assert (await _get("/api/v1/plans/admin/finance?months=6", superuser=False)).status_code == 403
        summary.assert_not_awaited()
        assert (await _get("/api/v1/plans/admin/finance?months=7")).status_code == 422
        assert (await _get("/api/v1/plans/admin/finance?months=6")).json() == {"months": 6}
        summary.assert_awaited_once_with(6)


async def test_the_database_figures_feed_the_summary():
    suffix = uuid.uuid4().hex[:8]
    async with db_client.async_session() as session:
        org = OrganizationModel(provider_id=f"fin-org-{suffix}")
        session.add(org)
        await session.flush()
        user = UserModel(
            provider_id=f"fin-user-{suffix}",
            role="partner_admin",
            name="Casa Partner",
            selected_organization_id=org.id,
        )
        session.add(user)
        await session.flush()
        agent = WorkflowModel(name="Desk", user_id=user.id, organization_id=org.id)
        session.add(agent)
        await session.flush()
        call = run(mode="twilio")
        session.add(
            WorkflowRunModel(
                name="call",
                workflow_id=agent.id,
                mode=call["mode"],
                usage_info=call["usage_info"],
                initial_context={
                    "phone_number": call["phone_number"],
                    "runtime_configuration": call["runtime_configuration"],
                },
            )
        )
        org_id, user_id = org.id, user.id
        await session.commit()

    before = await db_client.finance_minutes(datetime(2020, 1, 1, tzinfo=UTC))
    plan = dict(id=None, name="Starter", minutes=100, validity_days=30, price_usd_cents=1000)
    for session_id in (f"cs_paid_{suffix}", f"cs_open_{suffix}"):
        await db_client.create_pending_purchase(
            organization_id=org_id, user_id=user_id, plan=plan, stripe_session_id=session_id
        )
    await db_client.mark_purchase_paid(f"cs_paid_{suffix}", "pi_1")

    summary = await finance.finance_summary(3)

    row = next(o for o in summary["organizations"] if o["organization_id"] == org_id)
    assert row["name"] == "Casa Partner"
    assert row["revenue"] == 10.0
    assert row["minutes_used"] == 1.5
    # The seeded rate card prices gpt-4.1-mini, nova-3, aura-2 and India mobile.
    assert row["cost"] > 0
    assert summary["minutes"]["sold"] == round(before["sold"] + 100, 1)
    mine = [p for p in summary["recent_purchases"] if p["organization_id"] == org_id]
    assert sorted(p["status"] for p in mine) == ["paid", "pending"]
