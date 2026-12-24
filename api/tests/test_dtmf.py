"""Unit tests for DTMF validation, aggregation config, and schema."""

import importlib

import pytest
from pydantic import ValidationError

from api.enums import ToolCategory
from api.schemas.tool import CreateToolRequest, DtmfToolConfig, DtmfToolDefinition
from api.schemas.workflow_configurations import WorkflowConfigurationDefaults
from api.services.workflow.tools.dtmf import (
    DtmfValidationError,
    digits_only,
    dtmf_prompt_guidance,
    estimate_send_duration_secs,
    parse_dtmf_sequence,
    resolve_dtmf_runtime_config,
)


def test_parse_accepts_keypad_digits_and_pauses():
    tokens = parse_dtmf_sequence("1w2,3#")
    assert [token.value for token in tokens] == ["1", "w", "2", ",", "3", "#"]
    assert digits_only(tokens) == "123#"


def test_parse_ignores_whitespace():
    tokens = parse_dtmf_sequence(" 1 2 3 ")
    assert digits_only(tokens) == "123"


@pytest.mark.parametrize("sequence", ["", "www", "12A", "12-", "12."])
def test_parse_rejects_invalid_sequences(sequence):
    with pytest.raises(DtmfValidationError):
        parse_dtmf_sequence(sequence)


def test_parse_rejects_overlong_sequence():
    with pytest.raises(DtmfValidationError, match="at most"):
        parse_dtmf_sequence("1" * 65)


def test_estimate_send_duration_includes_pauses_and_gaps():
    tokens = parse_dtmf_sequence("12w")
    duration = estimate_send_duration_secs(
        tokens, digit_duration_ms=200, inter_digit_gap_ms=100
    )
    assert duration == pytest.approx(0.2 + 0.1 + 0.2 + 0.5)


def test_resolve_runtime_config_from_agent_settings():
    config = resolve_dtmf_runtime_config(
        {
            "dtmf_send_enabled": True,
            "dtmf_receive_enabled": True,
            "dtmf_inter_digit_timeout_secs": 3.5,
            "dtmf_termination_digit": "*",
            "dtmf_prefix": "KEYPAD: ",
        }
    )
    assert config.send_enabled is True
    assert config.receive_enabled is True
    assert config.inter_digit_timeout_secs == 3.5
    assert config.termination_digit == "*"
    assert config.prefix == "KEYPAD: "


def test_attached_dtmf_tool_cannot_reenable_agent_off_switches():
    config = resolve_dtmf_runtime_config(
        {"dtmf_send_enabled": False, "dtmf_receive_enabled": False},
        [{"enable_send": True, "enable_receive": True, "prefix": "DTMF: "}],
    )
    assert config.send_enabled is False
    assert config.receive_enabled is False


def test_attached_dtmf_tool_can_narrow_agent_on_switches():
    config = resolve_dtmf_runtime_config(
        {"dtmf_send_enabled": True, "dtmf_receive_enabled": True},
        [{"enable_send": False, "enable_receive": True}],
    )
    assert config.send_enabled is False
    assert config.receive_enabled is True


def test_runtime_prefix_is_sanitized_and_length_limited():
    config = resolve_dtmf_runtime_config(
        {"dtmf_prefix": "DTMF:\n" + ("x" * 40)},
    )
    assert "\n" not in config.prefix
    assert len(config.prefix) <= 32


def test_prompt_guidance_mentions_prefix_and_send_tool():
    config = resolve_dtmf_runtime_config(
        {"dtmf_send_enabled": True, "dtmf_receive_enabled": True}
    )
    guidance = dtmf_prompt_guidance(config)
    assert guidance is not None
    assert "DTMF: " in guidance
    assert "send_dtmf" in guidance


def test_dtmf_tool_schema_accepts_defaults():
    request = CreateToolRequest(
        name="Send DTMF",
        description="Press keys",
        category="dtmf",
        definition={"type": "dtmf", "config": {}},
    )
    assert request.category == ToolCategory.DTMF.value
    assert isinstance(request.definition, DtmfToolDefinition)
    assert request.definition.config.enable_send is True
    assert request.definition.config.termination_digit == "#"


def test_dtmf_tool_schema_rejects_invalid_terminator():
    with pytest.raises(ValidationError):
        DtmfToolConfig(termination_digit="1")


def test_workflow_configuration_accepts_dtmf_settings():
    config = WorkflowConfigurationDefaults.model_validate(
        {
            "dtmf_send_enabled": True,
            "dtmf_receive_enabled": True,
            "dtmf_inter_digit_timeout_secs": 2.0,
            "dtmf_termination_digit": "#",
            "dtmf_prefix": "DTMF: ",
        }
    )
    assert config.dtmf_send_enabled is True
    assert config.dtmf_receive_enabled is True


def test_dtmf_category_exists():
    assert ToolCategory.DTMF.value == "dtmf"


def test_dtmf_migration_present_and_chained(monkeypatch):
    dtmf = importlib.import_module(
        "api.alembic.versions.b1e8d5f32c91_add_dtmf_tool_category"
    )
    assert dtmf.revision == "b1e8d5f32c91"
    assert dtmf.down_revision == "v42_023"

    calls = []

    def fake_sync_enum_values(**kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(dtmf.op, "sync_enum_values", fake_sync_enum_values)
    dtmf.upgrade()
    dtmf.downgrade()
    assert calls[0]["new_values"][-4:] == ["dtmf", "native", "integration", "mcp"] or (
        "dtmf" in calls[0]["new_values"]
    )
    assert "dtmf" in calls[0]["new_values"]
    assert "dtmf" not in calls[1]["new_values"]


def test_alembic_graph_has_single_dtmf_head():
    from pathlib import Path

    from alembic.config import Config
    from alembic.script import ScriptDirectory

    ini = Path(__file__).resolve().parents[1] / "alembic.ini"
    script = ScriptDirectory.from_config(Config(str(ini)))
    heads = script.get_heads()
    assert heads == ["b1e8d5f32c91"]
    revision = script.get_revision("b1e8d5f32c91")
    assert revision.down_revision == "v42_023"
    from alembic.util.exc import CommandError

    with pytest.raises(CommandError):
        script.get_revision("a9d7c4e21b80")
