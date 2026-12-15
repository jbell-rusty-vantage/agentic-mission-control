"""Exercise research workspace configuration, materialization, capture and refusal offline."""

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from tests.conformance.providers.test_input_media import compile_sample
from tests.conformance.providers.test_scripted_submission import case
from tests.tables.compiler import test_compiler_table

from mission_control.adapters.providers.deep_agents.delivery import workspace_path
from mission_control.adapters.providers.deep_agents.sandbox_backend import ContractSandbox
from mission_control.adapters.providers.deep_agents.workspace_layout import (
    check_tools,
    place_layout,
)
from mission_control.application.engine.workspace_artifacts import (
    INDEX,
    MAX_FILE_BYTES,
    capture_workspace,
)
from mission_control.application.ports.provider_port import CollectedOutput, ProviderRefused
from mission_control.domain.agents.agent_configuration import (
    encode_agent_config,
    parse_worker_configuration,
)
from mission_control.domain.engine.canonical_json import encode_value, hash_bytes
from mission_control.domain.sandbox.research_workspace import child_note, layout_setting
from mission_control.domain.sandbox.sandbox_configuration import sandbox_lines, stage_sandbox

FIXTURE = Path(__file__).resolve().parents[3] / "tools/fixtures/graph/research-cell.yaml"


@pytest.mark.parametrize("name", ["research-pair.yaml", "research-media.yaml"])
async def test_rehearsals_lock_against_shipped_catalog(tmp_path, name, monkeypatch):
    rules = {
        **test_compiler_table.NO_SANDBOX_WORLD,
        "secrets": {"openai_api_key": {"state": "active", "hosts": ["api.openai.com"]}},
    }
    monkeypatch.setattr(test_compiler_table, "SANDBOX_WORLD", rules)
    manifest = FIXTURE.with_name(name).read_bytes()
    items = FIXTURE.parents[3] / "deployments/component-seed/items"
    pins = (
        "model/gpt-6-2-sol@1.yaml",
        "model/gpt-6-1-terra@1.yaml",
        "agent_profile/terra-subagent@1.yaml",
    )
    seed = {"seed": "shipped", "seed_files": {p: (items / p).read_text("utf8") for p in pins}}
    _, result = await compile_sample(tmp_path, manifest, seed=seed)
    assert result.graph and result.lock and not result.refusals, [
        (r.where, r.what) for r in result.refusals
    ]
    assert "review" in result.graph.stages


async def test_pinned_research_cell(tmp_path):
    _, result = await compile_sample(tmp_path, FIXTURE.read_bytes())
    assert result.graph and result.lock and not result.refusals, result.refusals
    sandbox = stage_sandbox(result.graph.stages["scan"].environment.values)
    assert sandbox.required_tools == ("python3", "source-check")
    layout = sandbox.workspace_layout
    assert layout.save_firecrawl and layout.capture and "tables" in layout.directories
    assert "source-check" in sandbox.setup[0] and "source-check" in layout.guide
    config = replace(case([]).cfg, sandbox=sandbox)
    assert parse_worker_configuration(encode_agent_config(config)).sandbox == sandbox
    assert layout.digest in str(sandbox_lines(sandbox, "scan"))
    assert "/workspace/readers/reader-1/" in child_note(config, "reader-1")
    with pytest.raises(ValueError):
        child_note(config, "../reader")
    assert "workspace_layout" not in encode_value(stage_sandbox({}))
    assert "required_tools" not in encode_value(stage_sandbox({}))


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (b"directories: [tables]", b"directories: [../outside]"),
        (b"[python3, source-check]", b"['python3 && echo bad']"),
        (b"@sha256:", b"@floating:"),
        (b"provider: docker", b"provider: langsmith"),
    ],
)
async def test_bad_recipe_or_layout_refused(tmp_path, before, after):
    manifest = FIXTURE.read_bytes().replace(before, after)
    _, result = await compile_sample(tmp_path, manifest)
    assert result.refusals


async def test_no_tool_or_workspace_collision_fails_closed():
    handle = Mock()
    handle.run.return_value = SimpleNamespace(
        exit_code=0, output='["/bin/python3",null]', truncated=False
    )
    backend = ContractSandbox(handle)
    with pytest.raises(ProviderRefused) as error:
        await check_tools(backend, ("python3", "absent"))
    assert error.value.reason == "required_tool"
    handle.place_layout.side_effect = ValueError("would replace a prior file")
    with pytest.raises(ProviderRefused):
        await place_layout(backend, layout_setting({}))


async def test_capture_keeps_receipts_redacts_text_and_reports_omissions():
    sample = case([])
    sink = sample.ctx.record
    layout = layout_setting({})
    sink.patterns = replace(sink.patterns, exact=("secret-1234",))
    files = []
    for path, data in [
        ("/START_HERE.md", layout.guide.encode()),
        ("/summaries/report.txt", b"hello secret-1234"),
        ("/firecrawl/.artifacts/a.txt", b"source"),
        ("/readers/a/test.bin", b"\xff\x00"),
        ("/outputs/../secret", b"not allowed"),
        ("/inputs/brief", b"not authorized"),
        ("/summaries/.hidden", b"hidden"),
        ("/outputs/bad.bin", b"\xffsecret-1234"),
    ]:
        digest = await sample.custody.put(None, data, "application/octet-stream")
        files.append(CollectedOutput(path, digest, len(data), "application/octet-stream"))
    files.append(replace(files[0], path="/outputs/large", size=MAX_FILE_BYTES + 1))
    await capture_workspace(sink, sample.custody, layout, files)
    opened = {op["facts"]["path"]: op for op in sample.rows.ops if op["op"] == "open"}
    assert set(opened) == {
        INDEX,
        "/workspace/START_HERE.md",
        "/workspace/summaries/report.txt",
        "/workspace/readers/a/test.bin",
        "/workspace/firecrawl/.artifacts/a.txt",
    }
    manifest = json.loads(sample.custody.blobs[opened[INDEX]["body"]["hash"]])
    assert manifest["status"] == "partial" and manifest["omitted"] == 2
    entry = opened["/workspace/summaries/report.txt"]
    assert sample.custody.blobs[entry["body"]["hash"]] == b"hello [redacted]"
    assert entry["facts"]["hash"] == hash_bytes(b"hello [redacted]")
    assert workspace_path("/firecrawl/.artifacts/a.txt")
    assert not workspace_path("/other/.artifacts/a.txt")


async def test_capture_disabled_or_sandbox_unavailable():
    sample = case([])
    await capture_workspace(
        sample.ctx.record, sample.custody, layout_setting({"capture": False}), []
    )
    assert not sample.rows.ops
    await capture_workspace(sample.ctx.record, sample.custody, layout_setting({}), None)
    assert sample.rows.ops[0]["facts"]["status"] == "unavailable"
