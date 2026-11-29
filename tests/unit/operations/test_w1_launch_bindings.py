"""`scripts/sprint_oc_w1_bindings.py`: the operator launch bindings the W1 worker reads.

An OpenAI row must carry `max_completion_tokens`: the exact OpenAI model factory refuses
`max_tokens` ("unsupported exact OpenAI model settings: max_tokens", the 2026-11-28 smoke).
"""

from __future__ import annotations

import importlib.util
import tomllib
from pathlib import Path
from types import ModuleType

import pytest

from mission_control.adapters.deep_agents.materializer import (
    AnthropicExactModelFactory,
    OpenAIExactModelFactory,
)

ROOT = Path(__file__).resolve().parents[3]


def _bindings() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "sprint_oc_w1_bindings", ROOT / "scripts" / "sprint_oc_w1_bindings.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_bound_profile_has_settings_its_vendor_factory_accepts() -> None:
    script = _bindings()
    rows = tomllib.loads(
        (ROOT / "deployments/ai-engineer/models.toml").read_text(encoding="utf-8")
    )["models"]
    vendors = {row["profile"]: row["vendor"] for row in rows}
    profiles = (*script.PROFILES, "judge.fallback", "child.fallback")
    document = script.build(ROOT, "ai-engineer", profiles)
    assert set(document["model_profiles"]) == set(profiles)
    allowed = {
        "openai": OpenAIExactModelFactory._allowed_settings,
        "anthropic": AnthropicExactModelFactory._allowed_settings,
    }
    for profile, bound in document["model_profiles"].items():
        settings = set(bound["settings"])
        assert settings <= allowed[vendors[profile]], profile
        if vendors[profile] == "openai":
            assert bound["settings"] == {"max_completion_tokens": script.OUTPUT_TOKENS}
    # The default file is unchanged: two Anthropic producer rows capped with `max_tokens`.
    default = script.build(ROOT, "ai-engineer")
    assert set(default["model_profiles"]) == set(script.PROFILES)


def test_an_unknown_profile_refuses() -> None:
    with pytest.raises(SystemExit, match="MODEL_PROFILE_UNKNOWN"):
        _bindings().build(ROOT, "ai-engineer", ("producer.default", "judge.typo"))
