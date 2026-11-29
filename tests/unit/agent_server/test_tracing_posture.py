"""The Agent Server's masked tracing posture holds without `agent_server/runtime.env`.

`langgraph dev --config agent_server/langgraph.json` resolves `"env": "runtime.env"` against the
working directory, so a launch from the repository root never reads it; the MC `.env` can still
switch LangSmith tracing on (`configure_langsmith_tracing`).
"""

from __future__ import annotations

import os

import pytest

from mission_control.adapters.agent_server import tracing


def test_unset_masks_default_to_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("AGENT_SERVER_LANGSMITH_PROJECT", "agent-server-test")
    for name in ("LANGSMITH_HIDE_INPUTS", "LANGSMITH_HIDE_OUTPUTS", "LANGSMITH_PROJECT"):
        monkeypatch.setenv(name, "")  # recorded, so the values set below are undone
        monkeypatch.delenv(name)
    tracing.configure_agent_server_tracing()
    assert os.environ["LANGSMITH_HIDE_INPUTS"] == os.environ["LANGSMITH_HIDE_OUTPUTS"] == "true"
    assert os.environ["LANGSMITH_PROJECT"] == "agent-server-test"


def test_an_explicit_unmasked_trace_still_refuses(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_HIDE_INPUTS", "false")
    monkeypatch.setenv("LANGSMITH_HIDE_OUTPUTS", "")
    monkeypatch.delenv("LANGSMITH_HIDE_OUTPUTS")
    with pytest.raises(RuntimeError, match="LANGSMITH_HIDE_INPUTS"):
        tracing.configure_agent_server_tracing()
