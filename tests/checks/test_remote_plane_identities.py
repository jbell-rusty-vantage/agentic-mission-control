"""Defect: remote installers can select a different target from the read-only plane registry."""

import tomllib
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]


def test_remote_plane_identities_match_the_installer_inputs() -> None:
    planes = tomllib.loads((ROOT / "tools/dev/planes.toml").read_text(encoding="utf-8"))["plane"]
    for app, key in (("ai-engineer", "aieng-db"), ("biotech", "biotech-db")):
        path = Path("deployments") / app / "target.toml"
        target = tomllib.loads((ROOT / path).read_text(encoding="utf-8"))["target"]
        assert f"platform/agentic-mission-control/{path.as_posix()}" in planes[key]["sources"]
        assert target["project_ref"] == planes[key]["project_ref"]
        assert target["installation_id"] == planes[key]["mc_installation_id"]

    graph_path = "deployments/biotech/graph.toml"
    graph = tomllib.loads((ROOT / graph_path).read_text(encoding="utf-8"))
    assert f"platform/agentic-mission-control/{graph_path}" in planes["biotech-graph"]["sources"]
    assert graph["graph"]["aura_instance_id"] == planes["biotech-graph"]["aura_instance_id"]
    assert graph["graph"]["host"] == urlsplit(planes["biotech-graph"]["uri"]).hostname
    assert planes["aieng-graph"]["aura_instance_id"] in graph["refuse"]["aura_instance_ids"]
