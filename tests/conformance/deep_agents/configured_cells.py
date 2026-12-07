"""Qualify sealed agent configuration on the pinned graph and a loopback MCP server."""

import asyncio
import json
import socket
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import UUID

import pytest
from tests.conformance.deep_agents.cell_evidence import (
    EVIDENCE,
    SUITES,
    UUID_TEXT,
    SessionRecording,
    verify_report,
    write_document,
)
from tests.conformance.providers.test_scripted_submission import case, drive

from mission_control.adapters.mcp.mcp_server_client import McpServerClient
from mission_control.adapters.providers.deep_agents import adapter as adapter_module
from mission_control.adapters.providers.deep_agents.kernel import catalog_hooks
from mission_control.application.engine.session_definitions import check_session_definitions
from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.domain.agents.agent_configuration import (
    ConfigHook,
    ConfigMcpServer,
    ConfigSkill,
)
from mission_control.domain.agents.remote_definitions import (
    ProbeFailed,
    definitions_hash,
    lock_definitions,
)
from mission_control.domain.engine.canonical_json import hash_canonical
from mission_control.domain.surface.edge_types import TenantId

EVENTS = (
    "before_session",
    "before_model",
    "after_model",
    "before_tool",
    "after_tool",
    "before_mcp",
    "after_mcp",
    "before_file_edit",
    "after_file_edit",
    "after_turn",
)
CELLS = (
    *(f"hook_at_{event}" for event in EVENTS),
    "skills",
    "mcp_servers",
    "remote_mcp_comparison",
    "hook_sources_shut",
    "hook_fail_closed",
)
REMOTE = "mcp__lookup__lookup"
TENANT = TenantId(UUID(int=0))


@asynccontextmanager
async def server():
    with TemporaryDirectory() as directory, socket.socket() as sock:
        switch = Path(directory) / "extra-tool"
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        script = SUITES.parent / "fixtures/mcp_fixture_server.py"
        client = McpServerClient(False)
        url = f"http://127.0.0.1:{port}/mcp"
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            str(script),
            "--port",
            str(port),
            "--switch",
            str(switch),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            async with asyncio.timeout(20):
                while process.returncode is None:
                    try:
                        definitions = await client.served(TENANT, url, {})
                        break
                    except ProbeFailed:
                        await asyncio.sleep(0.1)
                else:
                    raise RuntimeError("qualification MCP fixture exited")
            yield (
                client,
                ConfigMcpServer(
                    "mcp_server:lookup@1",
                    hash_canonical("lookup"),
                    "lookup",
                    url,
                    {},
                    ("lookup",),
                    definitions,
                    definitions_hash(definitions),
                    "stage",
                ),
                switch,
            )
        finally:
            if process.returncode is None:
                process.terminate()
            await process.wait()


def hook(event, action="observe", subject=None, amendment=None):
    return ConfigHook(
        f"hook:{event.replace('_', '-')}@1",
        hash_canonical([event, action, amendment]),
        event,
        subject,
        action,
        "protected" if action == "refuse" else None,
        amendment,
        1,
        True,
        "stage",
    )


def call(name, **arguments):
    return {"tool_calls": [{"name": name, "args": arguments}]}


async def session(client, remote, hooks, replies):
    sample = case([*replies, {"text": "complete"}])
    files = {"SKILL.md": "---\nname: observe\ndescription: Probe skill\n---\nUse source L-42."}
    skill = ConfigSkill("skill:observe@1", hash_canonical(files), "observe", files, "stage")
    sample.cfg = replace(sample.cfg, skills=(skill,), mcp_servers=(remote,), hooks=tuple(hooks))
    sample.adapter.caller = client
    recorded = SessionRecording()
    with recorded.observe(), patch.object(type(client), "call", wraps=client.call) as remote_call:
        spec, result = await drive(sample)
    assert result.end == "complete"
    ops = sample.rows.ops
    assert recorded.parts and recorded.requests and recorded.replies and ops
    events = [
        (op["facts"]["event"], op["facts"]["outcome"])
        for op in ops
        if op["op"] == "open" and op["kind"] == "hook_ran"
    ]
    evidence = {
        "inputs": {"hooks": [asdict(h) for h in sample.cfg.hooks], "replies": replies},
        "pin": version("deepagents"),
        "model_requests": recorded.requests,
        "model_replies": recorded.replies,
        "stream_parts": recorded.parts,
        "entries": ops,
        "remote_calls": [[args.args[-2], args.args[-1]] for args in remote_call.await_args_list],
    }
    return sample, spec, events, evidence


def observation(proof):
    """Compare the record and the provider boundaries while ignoring generated identities/clocks."""
    if "entries" not in proof:
        return proof
    assert all(proof[key] for key in ("entries", "model_requests", "model_replies", "stream_parts"))
    entries = []
    for row in proof["entries"]:
        if row["kind"] in ("hook_ran", "tool_call", "skill_loaded", "fault"):
            facts = {k: v for k, v in row["facts"].items() if k != "duration_ms"}
            if "scope" in facts:
                facts["scope"] = UUID_TEXT.sub("<id>", facts["scope"])
            entries.append([row["op"], row["kind"], facts, row.get("body"), row.get("uses")])
    final = [p["data"]["values"] for p in proof["stream_parts"] if p["type"] == "checkpoints"][-1]

    def messages(rows):
        return [
            {
                key: msg[key]
                for key in ("type", "name", "content", "tool_calls", "status")
                if key in msg
            }
            for msg in rows
        ]

    return {
        "inputs": proof["inputs"],
        "pin": proof["pin"],
        "entries": entries,
        "requests": [messages(req) for req in proof["model_requests"]],
        "replies": [messages(reply["chunks"]) for reply in proof["model_replies"]],
        "files": {path: f["content"] for path, f in final["files"].items()},
        "remote_calls": proof["remote_calls"],
    }


def publish(cell, sessions, record):
    suite = SUITES / cell
    path = suite / "session.json"
    document = {"cell": cell, "pin": version("deepagents"), "sessions": sessions}
    if record:
        write_document(path, document)
    saved = json.loads(path.read_bytes())
    assert saved["cell"] == cell and saved["pin"] == document["pin"]
    live = {name: observation(proof) for name, proof in sessions.items()}
    checked = {name: observation(proof) for name, proof in saved["sessions"].items()}
    assert live == checked, cell
    verify_report(
        suite,
        cell,
        {name: proof["inputs"] for name, proof in sessions.items()},
        document["pin"],
        EVIDENCE / f"{cell}.json",
        record=record,
        observations={"recording": hash_canonical(saved)},
    )


async def qualify(record=False, only=None):
    if only is not None and only not in CELLS:
        raise ValueError(f"Unknown qualification cell: {only}")
    async with server() as (client, remote, switch):
        lookup = call(REMOTE, query="L-42")
        write = call("write_file", file_path="/observed", content="initial")
        read = call("read_file", file_path="/skills/observe/SKILL.md")
        for event in EVENTS:
            cell = f"hook_at_{event}"
            if only and only != cell:
                continue
            file_event = event.endswith("file_edit")
            request = write if file_event else lookup
            subject = "/observed" if file_event else REMOTE
            patch_value = {"content": "rewritten"} if file_event else {"query": "rewritten"}
            actions = ["observe"]
            if event in ("before_tool", "before_mcp", "before_file_edit"):
                actions += ["rewrite", "refuse"]
            proofs = {}
            for action in actions:
                configured = hook(
                    event,
                    action,
                    subject if action != "observe" else None,
                    patch_value if action == "rewrite" else None,
                )
                _, _, ran, proof = await session(client, remote, [configured], [request])
                expected = {"observe": "observed", "rewrite": "rewrote", "refuse": "refused"}[
                    action
                ]
                count = 2 if event in ("before_model", "after_model") else 1
                assert ran == [(event, expected)] * count
                hook_entries = [
                    r for r in proof["entries"] if r["op"] == "open" and r["kind"] == "hook_ran"
                ]
                expected_subject = subject
                if event in ("before_session", "after_turn"):
                    expected_subject = None
                elif event in ("before_model", "after_model"):
                    expected_subject = "model:default@1"
                for row in hook_entries:
                    assert row["facts"]["subject"] == expected_subject
                    assert row["uses"] == [{"ref": configured.ref, "hash": configured.hash}]
                result = proof["model_requests"][-1][-1]
                assert result["name"] == ("write_file" if file_event else REMOTE)
                (close,) = [
                    r for r in proof["entries"] if r["kind"] == "tool_call" and r["op"] == "close"
                ]
                supplied = request["tool_calls"][0]["args"]
                dispatched = {**supplied, **patch_value} if action == "rewrite" else supplied
                assert json.loads(close["body"]["excerpt"])["arguments"] == dispatched, (
                    "dispatch arguments"
                )
                assert close["facts"]["status"] == ("error" if action == "refuse" else "ok")
                view = observation(proof)
                if action == "refuse":
                    assert result["status"] == "error" and configured.ref in result["content"]
                    assert not view["remote_calls"] and "/observed" not in view["files"]
                elif file_event:
                    assert result["status"] == "success"
                    assert view["files"]["/observed"] == (
                        "rewritten" if action == "rewrite" else "initial"
                    )
                else:
                    query = "rewritten" if action == "rewrite" else "L-42"
                    assert view["remote_calls"] == [["lookup", {"query": query}]], "remote dispatch"
                    assert result["content"] == f"fixture: {query}"
                proofs[action] = proof
            publish(cell, proofs, record)

        if only in (None, "skills"):
            _, _, _, proof = await session(client, remote, [], [read])
            (load,) = [
                r for r in proof["entries"] if r["kind"] == "skill_loaded" and r["op"] == "open"
            ]
            assert load["uses"][0]["ref"] == "skill:observe@1"
            assert "Use source L-42." in proof["model_requests"][-1][-1]["content"]
            publish("skills", {"sealed_skill_read": proof}, record)

        if only in (None, "mcp_servers"):
            _, _, _, proof = await session(client, remote, [], [lookup])
            assert proof["model_requests"][-1][-1]["content"] == "fixture: L-42"
            assert proof["remote_calls"] == [["lookup", {"query": "L-42"}]]
            publish("mcp_servers", {"loopback_call": proof}, record)

        if only in (None, "remote_mcp_comparison"):
            probes = {}
            for name in ("identical", "added", "restored"):
                if name == "added":
                    switch.touch()
                if name == "restored":
                    switch.unlink()
                served = await client.served(TENANT, remote.url, {})
                proof = {
                    "inputs": {"switch": name, "sealed": lock_definitions(remote.definitions)},
                    "served": lock_definitions(served),
                    "sealed": lock_definitions(remote.definitions),
                }
                if name == "added":
                    with pytest.raises(ProviderRefused) as failure:
                        await check_session_definitions([remote], TENANT, client)
                    proof["refusal"] = refusal_facts(failure.value)
                    assert (
                        failure.value.code == "REMOTE_DEFINITIONS_CHANGED"
                        and failure.value.reason == "added"
                    )
                    assert proof["served"] != proof["sealed"]
                else:
                    await check_session_definitions([remote], TENANT, client)
                    assert proof["served"] == proof["sealed"]
                probes[name] = proof
            publish("remote_mcp_comparison", probes, record)

        if only in (None, "hook_sources_shut"):
            sample, _, ran, proof = await session(client, remote, [hook("before_session")], [])
            assert ran == [("before_session", "observed")]
            with patch.object(adapter_module, "entry_points", return_value=["ambient"]):
                with pytest.raises(ProviderRefused) as failure:
                    adapter_module.DeepAgentsAdapter(sample.custody, sample.store, False)
            assert (failure.value.code, failure.value.reason) == (
                "PROVIDER_DRIFT",
                "profile_source",
            )
            publish(
                "hook_sources_shut",
                {
                    "ambient_profile": {
                        "inputs": {"entry_points": ["ambient"]},
                        **refusal_facts(failure.value),
                    },
                    "sealed_hooks": proof,
                },
                record,
            )

        if only in (None, "hook_fail_closed"):
            faults = {}
            evaluate = catalog_hooks.run_hooks
            for failure in ("raises", "timeout"):

                def fail(*args, failure=failure):
                    if failure == "timeout":
                        time.sleep(1.1)
                        return evaluate(*args)
                    raise RuntimeError("case fault")

                with patch.object(catalog_hooks, "run_hooks", fail):
                    _, _, _, proof = await session(client, remote, [hook("before_tool")], [lookup])
                msg = proof["model_requests"][-1][-1]
                reason = "TimeoutError" if failure == "timeout" else "RuntimeError"
                assert (
                    msg["name"] == REMOTE and msg["status"] == "error" and reason in msg["content"]
                )
                assert proof["remote_calls"] == []
                proof["inputs"]["injected_failure"] = failure
                faults[failure] = proof
            publish("hook_fail_closed", faults, record)


def refusal_facts(exc):
    return {"code": exc.code, "reason": exc.reason, "uses": [asdict(use) for use in exc.uses]}


if __name__ == "__main__":
    asyncio.run(
        qualify(
            record="--record" in sys.argv,
            only=next((a for a in sys.argv[1:] if a != "--record"), None),
        )
    )
