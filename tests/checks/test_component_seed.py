"""Defect: the real component seed (FV-D264) drifts from its pins, carries an item the catalog would
refuse, or loses the licence of a source it copies."""

import json

from tools.fixtures.graph.component_seed import PINS, SKILLS, SOURCES, check


def test_every_seed_item_passes_the_catalog_validator_at_its_pinned_hash():
    seen = check()
    kinds = {ref.partition(":")[0] for ref in seen}
    assert {"skill", "mcp_server", "model", "harness_profile", "hook"} <= kinds


def test_every_vendored_skill_names_its_source_commit_and_licence_and_the_licence_is_copied():
    pins = json.loads(PINS.read_bytes())
    for ref, row in pins["items"].items():
        if row["kind"] != "skill":
            continue
        source = SOURCES[row["source"]]
        assert row["commit"] == source["commit"] and row["license"] == source["license"], ref
        assert row["url"].startswith(f"{source['repository']}/tree/{source['commit']}/"), ref
    for source in SOURCES:
        assert (SKILLS / source / "LICENSE").read_text(encoding="utf-8").strip(), source
