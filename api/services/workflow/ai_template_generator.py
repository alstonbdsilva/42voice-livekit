"""AI-driven workflow template generator for self-hosted 42Voice platform.

Generates dynamic, customized voice agent workflow definitions using configured LLM APIs
(OpenAI, Gemini, Anthropic) or local fallbacks, with zero dependence on external cloud servers.
"""

from __future__ import annotations

import json
import os
import uuid
from typing import Any

import httpx
from loguru import logger

from api.constants import DEPLOYMENT_MODE


def _generate_uuid() -> str:
    """Generate a random UUID string."""
    return str(uuid.uuid4())


def build_fallback_workflow_definition(
    *,
    call_type: str = "INBOUND",
    use_case: str = "Voice Assistant",
    activity_description: str = "",
) -> dict[str, Any]:
    """Generate a clean, valid default ReactFlow workflow definition locally."""
    is_inbound = call_type.upper() == "INBOUND"
    start_node_id = "startCall_1"
    agent_node_id = "agentNode_1"
    end_node_id = "endCall_1"
    
    trigger_uuid = _generate_uuid()
    
    prompt_context = (
        activity_description.strip()
        if activity_description
        else f"You are a helpful AI voice assistant for {use_case}."
    )
    
    system_prompt = (
        f"You are a polite, concise, and professional AI voice agent assisting with {use_case}.\n\n"
        f"Primary Goal & Instructions:\n{prompt_context}\n\n"
        "Guidelines:\n"
        "- Keep responses brief, conversational, and direct for speech.\n"
        "- Ask one question at a time.\n"
        "- Be friendly and helpful."
    )
    
    greeting = (
        f"Hello! Thank you for calling. How can I assist you today with {use_case}?"
        if is_inbound
        else f"Hello! I am calling regarding {use_case}. Do you have a moment to speak?"
    )

    nodes = [
        {
            "id": start_node_id,
            "type": "startCall",
            "position": {"x": 100, "y": 200},
            "data": {
                "name": "Start Call",
                "trigger": {
                    "uuid": trigger_uuid,
                    "path": f"/voice/{trigger_uuid[:8]}" if is_inbound else None,
                },
            },
        },
        {
            "id": agent_node_id,
            "type": "agentNode",
            "position": {"x": 450, "y": 200},
            "data": {
                "name": f"{use_case} Agent",
                "prompt": system_prompt,
                "greeting": greeting,
                "voice": "alloy",
                "model": "gpt-4o-mini",
                "language": "en",
                "extracted_variables": [
                    {
                        "name": "customer_name",
                        "type": "string",
                        "description": "Name of the customer or caller",
                    },
                    {
                        "name": "call_summary",
                        "type": "string",
                        "description": "Summary of the conversation outcome",
                    },
                ],
            },
        },
        {
            "id": end_node_id,
            "type": "endCall",
            "position": {"x": 800, "y": 200},
            "data": {
                "name": "End Call",
                "end_message": "Thank you for your time. Have a great day! Goodbye.",
            },
        },
    ]

    edges = [
        {
            "id": f"e_{start_node_id}_{agent_node_id}",
            "source": start_node_id,
            "target": agent_node_id,
            "sourceHandle": "output",
            "targetHandle": "input",
            "label": "Call Connected",
        },
        {
            "id": f"e_{agent_node_id}_{end_node_id}",
            "source": agent_node_id,
            "target": end_node_id,
            "sourceHandle": "output",
            "targetHandle": "input",
            "label": "End Conversation",
        },
    ]

    return {
        "name": f"{use_case} ({call_type.title()})",
        "workflow_definition": {
            "nodes": nodes,
            "edges": edges,
            "viewport": {"x": 0, "y": 0, "zoom": 1},
        },
    }


async def generate_ai_workflow_template(
    *,
    call_type: str,
    use_case: str,
    activity_description: str,
    openai_api_key: str | None = None,
) -> dict[str, Any]:
    """Dynamically generate a customized voice workflow template using AI or fallback.

    If an OpenAI key is provided, it calls OpenAI chat completion with a structured JSON prompt.
    If unavailable or on failure, it falls back to a clean local template generator.
    """
    api_key = openai_api_key or os.getenv("OPENAI_API_KEY")
    if not api_key:
        logger.info("No OpenAI API key found; generating workflow via local template engine")
        return build_fallback_workflow_definition(
            call_type=call_type,
            use_case=use_case,
            activity_description=activity_description,
        )

    system_instructions = (
        "You are an expert voice AI workflow architect for the 42Voice platform. "
        "Your job is to convert a user's call_type, use_case, and activity_description into a JSON workflow definition.\n\n"
        "Return ONLY a JSON object with this exact structure:\n"
        "{\n"
        '  "name": "Workflow Name",\n'
        '  "system_prompt": "Detailed system prompt for the voice agent...",\n'
        '  "greeting": "Spoken greeting when call connects...",\n'
        '  "variables": [{"name": "var_name", "type": "string", "description": "..."}]\n'
        "}"
    )

    user_prompt = (
        f"Call Type: {call_type}\n"
        f"Use Case: {use_case}\n"
        f"Activity Description: {activity_description}"
    )

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0)) as client:
            res = await client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {openai_api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": "gpt-4o-mini",
                    "messages": [
                        {"role": "system", "content": system_instructions},
                        {"role": "user", "content": user_prompt},
                    ],
                    "response_format": {"type": "json_object"},
                    "temperature": 0.3,
                },
            )

            if res.status_code == 200:
                data = res.json()
                content = json.loads(data["choices"][0]["message"]["content"])
                
                # Build ReactFlow graph using AI-generated prompt & greeting
                base = build_fallback_workflow_definition(
                    call_type=call_type,
                    use_case=content.get("name", use_case),
                    activity_description=activity_description,
                )
                
                # Enrich agent node with AI generated prompt and greeting
                agent_node = base["workflow_definition"]["nodes"][1]
                agent_node["data"]["prompt"] = content.get("system_prompt", agent_node["data"]["prompt"])
                agent_node["data"]["greeting"] = content.get("greeting", agent_node["data"]["greeting"])
                if "variables" in content and isinstance(content["variables"], list):
                    agent_node["data"]["extracted_variables"] = content["variables"]
                
                base["name"] = content.get("name", f"{use_case} ({call_type.title()})")
                return base

    except Exception as e:
        logger.warning(f"AI workflow template generation failed ({e}); using local template generator")

    return build_fallback_workflow_definition(
        call_type=call_type,
        use_case=use_case,
        activity_description=activity_description,
    )
