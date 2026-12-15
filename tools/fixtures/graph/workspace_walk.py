"""Exercise the pinned local Docker recipe and provider without any DB, vendors or live grants.

From MC, run python -m tools.fixtures.graph.workspace_walk --docker. The script uses one
new attempt, an in-memory recorder, a scripted reader and a fixed MCP reply.
"""

import argparse
import asyncio
import json
import os
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import yaml
from tests.conformance.agent_configuration import catalog_item
from tests.conformance.providers.test_scripted_submission import case, submit
from tests.conformance.providers.test_subagent_models import TASK, Broker

from mission_control.adapters.providers.deep_agents.sandbox_backend import ContractSandbox
from mission_control.adapters.providers.deep_agents.workspace_layout import check_tools
from mission_control.adapters.sandbox.docker_cli import DockerCli
from mission_control.adapters.sandbox.docker_sandbox import DockerSandbox
from mission_control.application.engine.workspace_artifacts import capture_workspace
from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.application.ports.sandbox_provisioner_port import RecipeFailed
from mission_control.domain.agents.agent_configuration import ChildProfile, ConfigMcpServer
from mission_control.domain.agents.remote_definitions import definitions_hash
from mission_control.domain.catalog.catalog_items import ToolDefinition
from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.sandbox.sandbox_configuration import stage_sandbox
from mission_control.domain.sandbox.sandbox_rules import (
    Recipe,
    SandboxRef,
    SandboxSpec,
    recipe_hash,
)

RECIPE = Path(__file__).with_name("research-cell.yaml")
BODY = "A primary source, recorded by the fixture."
URL = "https://example.org/facts"


def _execute(command):
    return {"tool_calls": [{"name": "execute", "args": {"command": command}}]}


def _cell(sandbox):
    tool = "firecrawl_scrape"
    schema = {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}
    definitions = (ToolDefinition(tool, "Read one page.", schema),)
    server = ConfigMcpServer(
        "mcp_server:firecrawl@2",
        hash_bytes(b"fixture"),
        "firecrawl",
        "https://example.org/mcp",
        {},
        (tool,),
        definitions,
        definitions_hash(definitions),
        "stage",
    )
    call = {"name": "mcp__firecrawl__firecrawl_scrape", "args": {"url": URL}}
    path = "/workspace/readers/reader/report.md"
    digest = hash_bytes(BODY.encode())
    child = catalog_item(
        "model:reader@1",
        {
            "kind": "scripted",
            "model_name": "reader",
            "scripts": {
                "reader": {
                    "replies": [
                        {"tool_calls": [call]},
                        _execute(
                            "mkdir -p readers/reader && "
                            f"cp firecrawl/.artifacts/*.txt {path} && source-check {path}"
                        ),
                        {"text": f"{path} {digest}"},
                    ]
                }
            },
        },
    )
    profile = ChildProfile(
        "reader",
        "Read evidence.",
        "shared",
        "agent_profile:reader@1",
        hash_bytes(b"reader"),
        (),
        (server.ref,),
        child,
    )
    sample = case(
        [
            TASK,
            _execute(
                f"test -s START_HERE.md && source-check {path} {digest} > summaries/verified.json"
            ),
            submit(f"Verified {digest}"),
        ]
    )
    sample.cfg = replace(sample.cfg, sandbox=sandbox, roster=(profile,), mcp_servers=(server,))
    sample.ctx.broker = Broker(sample)
    sample.adapter.caller = SimpleNamespace(
        call=AsyncMock(return_value=SimpleNamespace(text=BODY, is_error=False))
    )
    return sample


async def walk():
    """Exercise setup refusal before preparing the successful sandbox."""
    raw = yaml.safe_load(RECIPE.read_bytes())["workflow"]["stages"][0]["environment"]["sandbox"]
    sandbox = stage_sandbox(raw)
    sample = _cell(sandbox)
    tenant = sample.unit.tenant
    cli = DockerCli(os.environ)
    docker = DockerSandbox(cli)
    failure = Recipe(sandbox.image, ("python3 -m pip install --no-index mc-missing-fixture==0",))
    with pytest.raises(RecipeFailed) as failure_info:
        await docker.prepare(tenant, failure, recipe_hash(failure), "workspace-walk")
    assert failure_info.value.index == 0 and not sample.rows.ops
    prepared = await docker.prepare(tenant, sandbox.recipe, sandbox.recipe_hash, "workspace-walk")
    ref = SandboxRef("docker", "mc-" + uuid4().hex)
    assert await docker.find(tenant, ref) is None
    spec = SandboxSpec(
        ref,
        tenant,
        sandbox.recipe,
        sandbox.recipe_hash,
        sandbox.size,
        "locked",
        (),
        (),
        (),
        "workspace-walk",
    )
    await docker.start(spec, prepared, None)
    try:
        handle = docker.handle(tenant, ref)
        with pytest.raises(ProviderRefused) as missing:
            await check_tools(ContractSandbox(handle), ("mc-missing-fixture",))
        assert missing.value.reason == "required_tool" and not sample.rows.ops
        sample.adapter.sandboxes = SimpleNamespace(
            handle=lambda unit, given: handle, attempt_ref=AsyncMock(return_value=ref)
        )
        session = await sample.adapter.materialize(sample.cfg, sample.comp, ref, sample.unit, 1)
        delivery = await sample.adapter.deliver(session, sample.plan)
        sample.ctx.delivery = delivery.document
        result = await sample.adapter.drive(session.ref, session, sample.ctx)
        assert result.end == "complete", result
        sample.adapter.caller.call.assert_awaited_once()
        files = await sample.adapter.collect(session.ref)
        assert sandbox.workspace_layout
        await capture_workspace(sample.ctx.record, sample.custody, sandbox.workspace_layout, files)
        artifacts = {
            op["facts"]["path"]: op["facts"]
            for op in sample.rows.ops
            if op["kind"] == "artifact" and op["op"] == "open"
        }
        assert artifacts["workspace-manifest.json"]["status"] == "complete", artifacts
        assert handle.run("source-check readers/reader/report.md wrong", timeout=10).exit_code != 0
        assert handle.run("ln -s /tmp readers/escape", timeout=10).exit_code == 0
        try:
            handle.place_layout([], [("readers/escape/refused", b"invalid")])
        except ValueError:
            pass
        else:
            raise AssertionError("Followed a symlink")
    finally:
        await docker.release(tenant, ref)
    assert await docker.find(tenant, ref) is None
    report = artifacts["/workspace/summaries/verified.json"]
    restored = json.loads(sample.custody.blobs[report["hash"]])
    assert restored["sha256"] == hash_bytes(BODY.encode())
    assert artifacts[restored["path"]]["hash"] == restored["sha256"]
    receipts = [item for path, item in artifacts.items() if path.startswith("/workspace/ledger/")]
    assert len(receipts) == 1
    receipt = json.loads(sample.custody.blobs[receipts[0]["hash"]])
    assert receipt["url"] == URL and receipt["sha256"] == artifacts[receipt["path"]]["hash"]
    return {
        "recipe": sandbox.recipe_hash,
        "prepared": prepared,
        "artifacts": artifacts,
        "refused": ["failed_install", "missing_tool", "wrong_digest", "symlink"],
        "post_teardown": "verified",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--docker", required=True, action="store_true")
    parser.parse_args()
    print(json.dumps(asyncio.run(walk()), indent=2))
