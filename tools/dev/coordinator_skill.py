"""Render the coordinator reference from the same release registry as the MCP binder and CLI."""

import argparse
import json
import shutil
import sys
from pathlib import Path

from mission_control.application.catalog.catalog_surface import (
    CATALOG_DESCRIBE,
    CATALOG_FIND,
    CATALOG_ORIENT,
)
from mission_control.application.launch.launch_surface import LAUNCH_START, LAUNCH_SUBMIT
from mission_control.application.workflow.workflow_surface import (
    WORKFLOW_COMPOSE,
    WORKFLOW_FIT,
    WORKFLOW_VALIDATE,
)
from mission_control.domain.engine.compiler import release_registries
from mission_control.domain.surface.snapshot_file import snapshot_from_json, snapshot_json
from mission_control.domain.surface.surface_generator import (
    mcp_tools,
    skill_entries,
    tool_list_items,
)

SKILL = Path(__file__).resolve().parents[2] / "skills/mission-control-coordinator"
# The authoring acts an agent's reference lists beside its reads, and the four first-contact
# navigation reads; named from their specs, so the reference follows a rename.
AUTHOR_ACTS = {
    spec.name for spec in (WORKFLOW_VALIDATE, WORKFLOW_COMPOSE, LAUNCH_SUBMIT, LAUNCH_START)
}
DISCOVERY = {spec.name for spec in (CATALOG_ORIENT, CATALOG_FIND, CATALOG_DESCRIBE, WORKFLOW_FIT)}


def artifacts(snapshot):
    visible = tool_list_items(mcp_tools(snapshot, "agent"))
    cli = {entry.name: entry.command_line for entry in skill_entries(snapshot)}
    selected = [
        tool
        for tool in visible
        if snapshot.entries[tool["name"]].mode == "read" or tool["name"] in AUTHOR_ACTS
    ]
    lines = [
        "# Mission Control operations",
        "",
        f"Release `{snapshot.release}` · Registry `{snapshot.registry_hash}`",
        "",
        "These are agent-visible reads and authoring actions at publication. "
        "Use the current connection’s listing to determine availability. "
        "Each schema gives the required arguments and declared limits.",
        "",
        "| Operation | Use | Required MCP arguments |",
        "|---|---|---|",
    ]
    result = {}
    for tool in selected:
        name = tool["name"]
        entry = snapshot.entries[name]
        schema = tool["inputSchema"]
        required = ", ".join(f"`{key}`" for key in schema.get("required", [])) or "None"
        summary = tool["description"].replace("|", "\\|").replace("\n", " ")
        lines.append(f"| [`{name}`]({name}.json) | {summary} | {required} |")
        record = {
            "mcp": tool,
            "mode": entry.mode,
            "reply_schema": entry.reply_schema,
            "document_field": entry.document_field,
            "contract_hash": entry.contract_hash,
        }
        if name in cli:
            record["missionctl"] = cli[name]
        result[f"{name}.json"] = (
            json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        )
    result["manifest-schema.json"] = (
        json.dumps(
            release_registries().manifest_schema(), ensure_ascii=False, indent=2, sort_keys=True
        )
        + "\n"
    )
    result["operations.md"] = "\n".join(lines) + "\n"
    return result


def current(runtime):
    sys.path.insert(0, str(runtime / "tools/dev"))
    from registry_snapshot import make_snapshot

    generated = make_snapshot()
    installed = snapshot_from_json(json.loads((runtime / ".generated/registry.json").read_bytes()))
    if snapshot_json(generated) != snapshot_json(installed):
        raise SystemExit("The runtime registry and its generated snapshot disagree.")
    return generated


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, default=Path.cwd())
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--install", type=Path, metavar="CODEX_HOME")
    parser.add_argument(
        "--require-discovery",
        action="store_true",
        help="Require all four first-contact navigation operations in the agent reference.",
    )
    args = parser.parse_args()
    snapshot = current(args.runtime.resolve())
    produced = artifacts(snapshot)
    if args.require_discovery:
        absent = sorted(name for name in DISCOVERY if name + ".json" not in produced)
        if absent:
            raise SystemExit("Agent MCP discovery operations unavailable: " + ", ".join(absent))
    folder = SKILL / "references"
    if args.check:
        actual = {p.name: p.read_text(encoding="utf-8") for p in folder.iterdir() if p.is_file()}
        if actual != produced:
            raise SystemExit("Coordinator references differ from the served release.")
    else:
        folder.mkdir(exist_ok=True)
        for path in folder.iterdir():
            if path.is_file() and path.name not in produced:
                raise SystemExit(f"Outdated reference {path.name}; remove it before publishing.")
        for name, value in produced.items():
            (folder / name).write_text(value, encoding="utf-8", newline="\n")
    if args.install:
        target = args.install / "skills" / SKILL.name
        shutil.copytree(SKILL, target, dirs_exist_ok=False)
    print(f"{len(produced) - 2} operation references verified at {snapshot.registry_hash}")


if __name__ == "__main__":
    main()
