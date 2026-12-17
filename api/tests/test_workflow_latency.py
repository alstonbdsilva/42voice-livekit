"""Latency plan L0 (where a turn's time goes) and L1 (new agents end turns sooner)."""

import uuid
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError

from api.db import db_client
from api.db.models import OrganizationModel, UserModel, WorkflowRunModel
from api.routes.workflow import router
from api.schemas.workflow_configurations import (
    NEW_AGENT_TURN_CONFIGURATION,
    WorkflowConfigurationDefaults,
)
from api.services.auth.depends import get_user
from api.services.billing.access import require_billing_write
from api.services.pipecat.realtime_feedback_events import build_latency_breakdown_event
from api.services.pipecat.run_pipeline import (
    _create_non_realtime_user_turn_stop_strategies,
)
from api.services.workflow.duplicate import duplicate_workflow
from api.services.workflow.latency import build_latency_summary
from api.services.workflow.qa.metrics import compute_call_metrics
from pipecat.observers.user_bot_latency_observer import (
    FunctionCallMetrics,
    LatencyBreakdown,
    LatencyContribution,
    LatencyOwnerKind,
    MeasuredFrom,
)


def _event(*stages, tools=False, measured_from=MeasuredFrom.USER_SILENCE):
    return build_latency_breakdown_event(
        LatencyBreakdown(
            measured_from=measured_from,
            total_secs=sum(s for _, s in stages),
            user_turn_secs=0.8,
            contributions=[
                LatencyContribution(
                    key=key,
                    label=key,
                    owner="x",
                    owner_kind=LatencyOwnerKind.PIPELINE,
                    start_time=0,
                    duration_secs=secs,
                )
                for key, secs in stages
            ],
            function_calls=[
                FunctionCallMetrics(function_name="f", start_time=0, duration_secs=0.1)
            ]
            if tools
            else [],
        )
    )


def test_greeting_is_not_recorded():
    assert _event(("llm", 1), measured_from=MeasuredFrom.CLIENT_CONNECTED) is None
    assert _event(measured_from=None) is None


def test_summary_percentiles_and_tool_turns_apart():
    turns = [_event(("llm", n / 10), ("tts", 0.1)) for n in range(1, 21)]
    result = build_latency_summary(
        [
            turns[:10],
            turns[10:],
            [_event(("llm", 0.5), ("handler", 1), ("llm", 0.7), tools=True)],
            None,
            [{"type": "rtf-bot-text", "payload": {"text": "hi"}}],
        ]
    )
    assert result["calls"] == 3
    assert result["turns"]["total"] == {"count": 20, "p50_ms": 1100, "p95_ms": 2000}
    assert result["turns"]["turn_end"]["p50_ms"] == 800
    assert result["turns"]["stages"][0] == {
        "key": "llm",
        "count": 20,
        "p50_ms": 1000,
        "p95_ms": 1900,
    }
    # Two LLM requests in one turn are one 1200 ms wait, not two samples.
    assert result["tool_turns"]["stages"][0] == {
        "key": "llm",
        "count": 1,
        "p50_ms": 1200,
        "p95_ms": 1200,
    }


def test_breakdown_does_not_count_as_a_latency_in_qa():
    assert compute_call_metrics([_event(("llm", 1))])["avg_latency_seconds"] is None


@pytest.mark.parametrize(
    "configs,expected",
    [({}, 0.6), ({"user_speech_timeout": None}, 0.6), ({"user_speech_timeout": 0.3}, 0.3)],
)
def test_user_speech_timeout(configs, expected):
    [strategy] = _create_non_realtime_user_turn_stop_strategies(
        configs, uses_external_turns=False
    )
    assert strategy._user_speech_timeout == expected


def test_user_speech_timeout_bounds_and_unchanged_defaults():
    for bad in (0, 3.5):
        with pytest.raises(ValidationError):
            WorkflowConfigurationDefaults(user_speech_timeout=bad)
    defaults = WorkflowConfigurationDefaults()
    assert defaults.turn_stop_strategy == "transcription"
    assert defaults.smart_turn_stop_secs == 2.0


# ---------------------------------------------------------------- with the DB
@pytest.fixture
async def orgs(setup_test_database):
    s = uuid.uuid4().hex[:8]
    async with db_client.async_session() as session:
        made = []
        for n in ("a", "b"):
            user = UserModel(provider_id=f"lat-{n}-{s}", role="partner_admin")
            org = OrganizationModel(provider_id=f"lat-org-{n}-{s}")
            session.add_all([user, org])
            await session.flush()
            made.append(
                SimpleNamespace(
                    id=user.id,
                    provider_id=user.provider_id,
                    role="partner_admin",
                    is_superuser=False,
                    selected_organization_id=org.id,
                )
            )
        await session.commit()
    return made


def _client(user):
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_user] = lambda: user
    app.dependency_overrides[require_billing_write] = lambda: None
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def test_new_agent_gets_smart_turn_and_duplicate_keeps_source(orgs):
    owner, _ = orgs
    async with _client(owner) as http:
        res = await http.post(
            "/workflow/create/definition",
            json={"name": "new", "workflow_definition": {"nodes": [], "edges": []}},
        )
    assert res.status_code == 200, res.text
    created = await db_client.get_workflow(
        res.json()["id"], organization_id=owner.selected_organization_id
    )
    assert (
        created.released_definition.workflow_configurations
        == NEW_AGENT_TURN_CONFIGURATION
    )

    # An existing agent that never set these keys stays that way when copied.
    old = await db_client.create_workflow(
        "old", {"nodes": [], "edges": []}, owner.id, owner.selected_organization_id
    )
    copy = await duplicate_workflow(old.id, owner.selected_organization_id, owner.id)
    assert "turn_stop_strategy" not in (
        copy.released_definition.workflow_configurations or {}
    )


async def test_latency_route_is_scoped_to_the_organization(orgs):
    owner, stranger = orgs
    wf = await db_client.create_workflow(
        "timed", {"nodes": [], "edges": []}, owner.id, owner.selected_organization_id
    )
    event = _event(("llm", 0.4), ("tts", 0.2))
    async with db_client.async_session() as session:
        for mode, logs in (
            ("twilio", {"realtime_feedback_events": [event]}),
            ("twilio", {}),
            ("textchat", {"realtime_feedback_events": [event]}),
        ):
            session.add(
                WorkflowRunModel(name="r", workflow_id=wf.id, mode=mode, logs=logs)
            )
        await session.commit()

    async with _client(owner) as http:
        res = await http.get(f"/workflow/{wf.id}/latency")
    assert res.status_code == 200, res.text
    assert res.json()["calls"] == 1
    assert res.json()["turns"]["total"] == {"count": 1, "p50_ms": 600, "p95_ms": 600}

    async with _client(stranger) as http:
        assert (await http.get(f"/workflow/{wf.id}/latency")).status_code == 404
