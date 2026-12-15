"""Run the MC part of the four-clone AI Engineer lab. See docs/CLOUD.md."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import tomllib
from pathlib import Path
from typing import Any

import httpx
from tools.dev import cloud_knowledge, cloud_launch, runs, secrets_push, stack
from tools.dev.cloud_stack import CloudRefused, CloudStack, require

from mission_control.application.run.knowledge_port import KnowledgeFailure

ACTIONS = ("prepare", "bind", "status", "verify", "mission", "secrets", "down")
# The name map remains authoritative. Never widen the cloud destination set implicitly.
ALLOWED = {
    "openai_api_key": ["api.openai.com"],
    "anthropic_api_key": ["api.anthropic.com"],
    "tavily_api_key": ["mcp.tavily.com", "api.tavily.com"],
    "firecrawl_api_key": ["mcp.firecrawl.dev", "api.firecrawl.dev"],
}


def _read_secret_metadata(reviewer: runs.Client) -> dict[str, Any]:
    """A name omitted from an early page can still be active or archived."""
    found: dict[str, Any] = {}
    query: dict[str, str] = {}
    while True:
        reply = reviewer.call("access_secret_list", query)
        for row in reply["secrets"]:
            require(row["name"] not in found, "SECRET_REVIEW_REQUIRED")
            found[row["name"]] = row
        page = reply["page"]
        if page["more"] is False:
            require(page["next"] is None, "SECRET_REVIEW_REQUIRED")
            return found
        require(
            reply["secrets"] and page["next"] == reply["secrets"][-1]["name"],
            "SECRET_REVIEW_REQUIRED",
        )
        query = {"after": page["next"]}


def import_selected(lab: CloudStack, names: list[str], values: object) -> dict[str, Any]:
    """Consume explicit selections via a private pipe. Never read .env or replace secrets."""
    require(lab.task.get("providerProfile") == "live", "LIVE_PROFILE_REQUIRED")
    mapping = tomllib.loads(secrets_push.MAP.read_text("utf-8"))
    require(
        names and len(set(names)) == len(names) and set(names) <= ALLOWED.keys(), "SECRET_SELECTION"
    )
    for name in names:
        require(mapping[name]["hosts"] == ALLOWED[name], "HOST_GRANT_DRIFT")
    require(
        isinstance(values, dict)
        and set(values) == {mapping[name]["env"] for name in names}
        and all(
            isinstance(value, str)
            and value.strip() == value
            and value
            and "\r" not in value
            and "\n" not in value
            for value in values.values()
        ),
        "SECRET_INPUT_REQUIRED",
    )
    reviewer = cloud_launch.client(lab, reviewer=True)

    existing = _read_secret_metadata(reviewer)
    for name in names:
        if name in existing:
            require(
                existing[name]["state"] == "active"
                and sorted(existing[name]["hosts"]) == sorted(ALLOWED[name]),
                "SECRET_REVIEW_REQUIRED",
            )
    _, failed = secrets_push.import_secrets(reviewer, existing, mapping, values, names)
    active = _read_secret_metadata(reviewer)
    for name in names:
        require(
            not failed
            and name in active
            and active[name]["state"] == "active"
            and sorted(active[name]["hosts"]) == sorted(ALLOWED[name]),
            "SECRET_IMPORT_FAILED",
        )
    return {"active": {name: ALLOWED[name] for name in names}}


def execute(args: argparse.Namespace) -> dict[str, Any]:
    """Start without authority, connect after KS readiness, then verify or submit."""
    action = args.action
    require(not (args.inputs or args.manifest) or action == "mission", "MISSION_ONLY")
    require(not args.name or action == "secrets", "SECRET_SELECTION")
    state = args.state
    if action == "down" and not (state / "mc/stack.json").exists():
        return {"stack": "absent"}
    lab = CloudStack(state, create=action == "prepare", configure=action in {"prepare", "bind"})
    if action == "down":
        lab.stop()
        return {"stack": "stopped", "project": lab.project}
    if action == "prepare":
        cloud_knowledge.prepare_issuer(lab.folder)
        lab.prepare()
        return lab.health()
    health = lab.health()
    if action == "secrets":
        raw = sys.stdin.buffer.read(65537)
        require(0 < len(raw) <= 65536, "SECRET_INPUT_REQUIRED")
        return import_selected(lab, args.name, json.loads(raw))
    if action == "verify":
        require(lab.task.get("providerProfile") is None, "SYNTHETIC_ONLY")
    route = cloud_knowledge.workflow(lab)
    if action != "status":
        asyncio.run(cloud_knowledge.probe(route, negative=action == "verify"))
    cloud_knowledge.check_files(lab, route, install=action == "bind")
    if action == "bind":
        lab.bind()
        health = lab.health()
    require(lab.bound(), "BIND_REQUIRED")
    if action == "mission":
        return cloud_launch.mission(lab, args.manifest, args.inputs)
    if action == "verify":
        return cloud_launch.verify(lab)
    return {**health, "catalog": route["catalog_hash"]}


def stack_failure(error: stack.StackError) -> str:
    """Classify the failed step without returning potentially private command output."""
    message = str(error)
    for prefix, code in (
        ("docker compose up --detach --build ", "EXIT_BUILD_OR_START_FAILED"),
        ("docker compose up ", "COMPOSE_UP_FAILED"),
        ("docker compose start ", "COMPOSE_RESUME_FAILED"),
        ("docker compose config ", "COMPOSE_CONFIG_FAILED"),
        ("the installer refused:", "STACK_INSTALL_REFUSED"),
        ("Temporal's schema on temporal-store failed", "TEMPORAL_SCHEMA_FAILED"),
        ("the service ", "STACK_SERVICE_TIMEOUT"),
        ("cannot start ", "STACK_PORT_BUSY"),
        ("no free port ", "STACK_PORT_EXHAUSTED"),
    ):
        if message.startswith(prefix):
            return code
    return "STACK_FAILURE"


def main() -> int:
    """Emit only bounded results or a refusal code. Keep raw diagnostics private."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=ACTIONS)
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--inputs", type=Path)
    parser.add_argument("--name", action="append", default=[])
    args = parser.parse_args()
    os.umask(0o077)
    try:
        report = execute(args)
    except CloudRefused as error:
        code = str(error)
    except runs.Refused as error:
        code = error.codes[0] if error.codes else "MC_HTTP_REFUSED"
    except KnowledgeFailure as error:
        code = "KS_" + error.code
    except (runs.NotReady, httpx.HTTPError):
        code = "HTTP_UNAVAILABLE"
    except stack.StackError as error:
        code = stack_failure(error)
    except Exception as error:
        # Some subprocess and DB errors contain connection strings or caller-supplied JSON.
        code = "MC_" + type(error).__name__.upper()
    else:
        print(json.dumps({"ok": True, **report}))
        return 0
    safe = code if re.fullmatch("[A-Z][A-Z_0-9]{1,63}", code) else "MC_REFUSED"
    print(json.dumps({"ok": False, "code": safe}))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
