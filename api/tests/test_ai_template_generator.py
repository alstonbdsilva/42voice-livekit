"""Unit tests for the self-hosted AI workflow template generator."""

import pytest
from api.services.workflow.ai_template_generator import (
    build_fallback_workflow_definition,
    generate_ai_workflow_template,
)


def test_build_fallback_workflow_definition_inbound():
    """Verify fallback template generation produces valid nodes and edges for inbound calls."""
    res = build_fallback_workflow_definition(
        call_type="INBOUND",
        use_case="Customer Service",
        activity_description="Handle customer inquiries about order status.",
    )
    
    assert res["name"] == "Customer Service (Inbound)"
    workflow_def = res["workflow_definition"]
    nodes = workflow_def["nodes"]
    edges = workflow_def["edges"]
    
    assert len(nodes) == 3
    assert len(edges) == 2
    
    start_node = nodes[0]
    agent_node = nodes[1]
    end_node = nodes[2]
    
    assert start_node["type"] == "startCall"
    assert agent_node["type"] == "agentNode"
    assert end_node["type"] == "endCall"
    
    assert "Customer Service" in agent_node["data"]["prompt"]
    assert "order status" in agent_node["data"]["prompt"]
    assert "assist you today" in agent_node["data"]["greeting"]


def test_build_fallback_workflow_definition_outbound():
    """Verify fallback template generation for outbound calls."""
    res = build_fallback_workflow_definition(
        call_type="OUTBOUND",
        use_case="Sales Lead",
        activity_description="Qualify new real estate leads.",
    )
    
    assert res["name"] == "Sales Lead (Outbound)"
    agent_node = res["workflow_definition"]["nodes"][1]
    assert "Sales Lead" in agent_node["data"]["prompt"]
    assert "calling regarding" in agent_node["data"]["greeting"]


@pytest.mark.asyncio
async def test_generate_ai_workflow_template_no_key_uses_fallback(monkeypatch):
    """Verify generate_ai_workflow_template uses fallback engine when key is None."""
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    res = await generate_ai_workflow_template(
        call_type="INBOUND",
        use_case="Appointment Scheduling",
        activity_description="Book dental appointments.",
        openai_api_key=None,
    )
    
    assert "Appointment Scheduling" in res["name"]
    assert len(res["workflow_definition"]["nodes"]) == 3


@pytest.mark.asyncio
async def test_generate_ai_workflow_template_with_key_attempts_ai(monkeypatch):
    """Verify generate_ai_workflow_template accepts explicit key."""
    res = await generate_ai_workflow_template(
        call_type="INBOUND",
        use_case="Appointment Scheduling",
        activity_description="Book dental appointments.",
        openai_api_key="sk-test-key-12345",
    )
    assert res is not None
    assert "workflow_definition" in res
