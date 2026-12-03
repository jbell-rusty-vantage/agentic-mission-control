"""Defect: an installed profile entry point can change the package prompt, tools and middleware."""

from pathlib import Path

import pytest

from mission_control.adapters.providers.deep_agents.adapter import DeepAgentsAdapter
from mission_control.application.ports.provider_port import ProviderRefused


def test_distribution_profile_refused_before_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dist_info = tmp_path / "untrusted_profile-1.0.dist-info"
    dist_info.mkdir()
    (dist_info / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: untrusted-profile\nVersion: 1.0\n",
        encoding="utf-8",
    )
    (dist_info / "entry_points.txt").write_text(
        "[deepagents.harness_profiles]\nforeign = untrusted_profile:profile\n",
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    with pytest.raises(ProviderRefused) as caught:
        DeepAgentsAdapter(custody=None, store=None, production=True)
    assert (caught.value.code, caught.value.reason) == ("PROVIDER_DRIFT", "profile_source")
