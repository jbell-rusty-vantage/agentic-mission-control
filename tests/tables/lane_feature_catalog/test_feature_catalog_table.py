"""The retained Deep Agents lane reads its feature catalog and validates its configurations."""

import pytest

from mission_control.domain.capabilities.features.deep_agents import DEEP_AGENTS_FEATURES


def test_lane_catalog_keeps_the_declared_features() -> None:
    assert [row.id for row in DEEP_AGENTS_FEATURES] == [
        "deep_agents.filesystem",
        "deep_agents.bash",
        "deep_agents.todo_list",
        "deep_agents.context_editing",
        "deep_agents.summarization",
        "deep_agents.call_limits",
        "deep_agents.filesystem_permissions",
        "deep_agents.memory",
        "deep_agents.rubric",
        "deep_agents.code_interpreter",
    ]


def test_summarization_accepts_a_trigger_and_refuses_an_empty_configuration() -> None:
    row = next(row for row in DEEP_AGENTS_FEATURES if row.id == "deep_agents.summarization")
    assert row.validate_config({"trigger_messages": 10}) == {
        "trigger_messages": 10,
        "trigger_tokens": None,
        "keep_messages": 20,
    }
    with pytest.raises(ValueError, match="summarization needs trigger_messages or trigger_tokens"):
        row.validate_config({})
