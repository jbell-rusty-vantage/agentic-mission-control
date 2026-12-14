"""Defect: the real component seed (FV-D264; 3.0.0 of 2026-12-14) drifts from its pins, carries an
item the catalog would refuse, loses the licence of a source it copies, loses its version, or puts
an import item other than the one `catalog_import` would put."""

import json

from tools.fixtures.graph.component_seed import (
    IMPORTS,
    PINS,
    SEED_VERSION,
    SKILLS,
    SOURCES,
    check,
    import_documents,
    put_document,
)

from mission_control.domain.catalog.catalog_items import read_item_file


def test_every_seed_item_passes_the_catalog_validator_at_its_pinned_hash():
    seen = check()
    kinds = {ref.partition(":")[0] for ref in seen}
    assert {"skill", "mcp_server", "model", "harness_profile", "hook"} <= kinds
    assert json.loads(PINS.read_bytes())["seed"]["version"] == SEED_VERSION


def test_every_vendored_skill_names_its_source_commit_and_licence_and_the_licence_is_copied():
    pins = json.loads(PINS.read_bytes())
    for ref, row in pins["items"].items():
        if row["kind"] != "skill" or "import" in row:
            continue
        source = SOURCES[row["source"]]
        assert row["commit"] == source["commit"] and row["license"] == source["license"], ref
        assert row["url"].startswith(f"{source['repository']}/tree/{source['commit']}/"), ref
    for source in SOURCES:
        assert (SKILLS / source / "LICENSE").read_text(encoding="utf-8").strip(), source


def test_an_import_item_is_the_skill_catalog_entry_at_its_version_in_its_collection():
    for name, spec in IMPORTS.items():
        for path, data in import_documents(name):
            item = read_item_file(data)
            assert item.body["source"] == {"collection": spec["collection"]}, item.ref
            assert item.ref.startswith(f"skill:{path.rpartition('/')[2]}@"), item.ref


def test_an_mcp_server_is_put_with_its_recorded_definitions_at_its_pinned_hashes():
    pins = json.loads(PINS.read_bytes())["items"]
    servers = [ref for ref, row in pins.items() if row["kind"] == "mcp_server"]
    assert {"mcp_server:tavily@2", "mcp_server:firecrawl@2"} <= set(servers)
    for ref in servers:
        path = "items/" + ref.replace(":", "/") + ".yaml"
        put = read_item_file(put_document(path, (PINS.parent / path).read_bytes()))
        assert put.hash == pins[ref]["item_hash"], ref
        assert put.definitions_hash == pins[ref]["definitions_hash"], ref
