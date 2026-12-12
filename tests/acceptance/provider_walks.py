"""The provider's six launch, fit and tracing walks over the installed surfaces."""

import asyncio
import base64
import json
import os
import re
import shutil
import tomllib
from pathlib import Path
from uuid import UUID

import pytest
import yaml
from temporalio.client import Client
from tests.acceptance.engine_histories import assert_histories
from tests.acceptance.engine_walk import (
    configured,
    fixture_agent,
    launch,
    wait_for_end,
)
from tests.acceptance.launch_walk import MANIFESTS, LaunchWalk
from tests.acceptance.session_history_walk import assert_outcome, fixture_files
from tests.acceptance.test_01_architecture import ROOT, run_dev
from tests.acceptance.test_03_manifest_and_compiler import FIXTURES, api, check
from tests.conformance.deep_agents.cell_evidence import comparable_entries
from tests.conformance.deep_agents.record_fixture import real_provider

from mission_control.adapters.providers.deep_agents.checkpoint_store import (
    CheckpointStore,
    config_for,
)
from mission_control.adapters.providers.deep_agents.classify import saved_messages
from mission_control.domain.engine.canonical_json import hash_bytes, write_canonical
from mission_control.domain.engine.unit_wire import UnitRef
from mission_control_db_contract.disposable import find_generated_folder

PACKAGE = ROOT / "src/mission_control/adapters/providers/deep_agents"


def lines(walk, run, stage):
    fields = {"run_id": run, "address": stage}
    result = []
    while True:
        page = walk.reply(walk.request("run_entries", fields))
        result.extend(page["entries"])
        if page["next"] is None:
            break
        assert page["next"] > (fields.get("after") or 0)
        fields["after"] = page["next"]
    assert result and [r["position"] for r in result] == sorted({r["position"] for r in result})
    assert len({r["key"] for r in result}) == len(result)
    return result


def opened(walk, run, entry):
    fields = {"run_id": run, "address": entry["address"]}
    content = bytearray()
    while True:
        reply = walk.reply(walk.request("run_entry", fields))
        assert reply["state"] == "present" and reply["offset"] == len(content)
        content.extend(
            reply["text"].encode()
            if reply["text"] is not None
            else base64.b64decode(reply["base64"])
        )
        if reply["next"] is None:
            break
        fields["offset"] = reply["next"]
    assert entry["body"]["hash"] == reply["hash"] == hash_bytes(bytes(content))
    return bytes(content)


async def checkpoint(walk, run, stage, thread):
    tenant = yaml.safe_load(
        await asyncio.to_thread(Path(walk.env["MC_INSTALLATION_FILE"]).read_bytes)
    )["tenant"]
    unit = UnitRef(UUID(tenant["id"]), tenant["application"], UUID(run), stage, 1)
    async with real_provider(walk.env, unit) as fixture:
        saver = CheckpointStore(fixture.pool, fixture.custody).for_session(
            fixture.scope, unit.run_id, stage, 1, 1
        )
        config = config_for(thread)
        points = {item.checkpoint["id"] async for item in saver.alist(config)}
        return points, await saved_messages(saver, config)


async def assert_no_history_bodies(walk, run, forbidden):
    env = walk.env
    tenant = yaml.safe_load(await asyncio.to_thread(Path(env["MC_INSTALLATION_FILE"]).read_bytes))[
        "tenant"
    ]
    client = await Client.connect(
        env["MC_TEMPORAL_ADDRESS"], namespace=env["MC_TEMPORAL_NAMESPACE"]
    )
    for stage in ("scan", "summarize"):
        workflow = (
            f"mc/{env['MC_INSTALLATION']}/{tenant['application']}/run/{run}/{stage}/attempt:1"
        )
        history = await client.get_workflow_handle(workflow).fetch_history()
        for event in history.events:
            wire = event.SerializeToString()
            assert all(body not in wire for body in forbidden), (stage, event.event_id)


def verify_f0(walk, seal):
    pins = tomllib.loads((PACKAGE / "pins.toml").read_text())["pins"]
    assert len(pins) == 10
    expected = {
        "scan": write_canonical({"sdk_count": 1, "sdks": [{"name": "x", "version": "1"}]}),
        "summarize": b"One SDK: x, version 1.",
    }
    run = seal["run_id"]
    units = walk.reply(walk.request("run_units", {"run_id": run}))["units"]
    assert [(u["address"], u["settlement"]) for u in units] == [
        ("scan", "complete"),
        ("summarize", "complete"),
    ]
    for stage, value in expected.items():
        rows = lines(walk, run, stage)
        assert [r["kind"] for r in rows[:2]] == ["session_started", "plan_delivered"]
        assert rows[-1]["kind"] == "session_ended" and any(r["kind"] == "model_call" for r in rows)
        start = json.loads(opened(walk, run, rows[0]))
        assert start["pins"] == pins and start["model"] == "model:default@1"
        assert start["placements"] and all(
            re.fullmatch(r"sha256:[0-9a-f]{64}", p["hash"]) for p in start["placements"]
        )
        points = [r["facts"]["handle"] for r in rows if r["kind"] == "point"]
        saved, _ = asyncio.run(checkpoint(walk, run, stage, points[0]["thread_id"]))
        assert saved == {p["checkpoint_id"] for p in points}
        (out,) = [r for r in rows if r["kind"] == "output_submitted"]
        body = opened(walk, run, out)
        assert body == value
        assert {
            **out["facts"],
            **{k: out["body"][k] for k in ("hash", "size", "media_type")},
        } == {
            "name": "sdks" if stage == "scan" else "summary",
            "hash": hash_bytes(value),
            "size": len(value),
            "media_type": "application/json" if stage == "scan" else "text/markdown",
            "facts": {"sdk_count": 1} if stage == "scan" else {},
        }
    asyncio.run(assert_histories(walk.env, run))
    asyncio.run(assert_no_history_bodies(walk, run, (b"agent SDKs", *expected.values())))


def verify_outcomes(directory, names):
    seed = directory / "seed"
    shutil.copytree(FIXTURES / "seed_f0", seed)
    manifests = {name: fixture_files(directory, seed, name) for name in names}
    with configured(seed):
        for name, manifest in manifests.items():
            walk = LaunchWalk(manifest, {"topic": "agent SDKs"}, fixture_agent())
            run = launch(walk)["run_id"]
            assert_outcome(walk, run, name)
            rows = lines(walk, run, "scan")
            if name == "ac4":
                (repair,) = [r for r in rows if r["facts"].get("message_id") == "mc:repair:1:1"]
                (out,) = [r for r in rows if r["kind"] == "output_submitted"]
                assert repair["facts"]["role"] == "system" and b"sdks" in opened(walk, run, repair)
                assert (
                    repair["seq"]
                    < next(
                        r["seq"]
                        for r in rows
                        if r["kind"] == "model_call" and r["seq"] > repair["seq"]
                    )
                    < out["seq"]
                )
                point = next(r["facts"]["handle"] for r in rows if r["kind"] == "point")
                _, messages = asyncio.run(checkpoint(walk, run, "scan", point["thread_id"]))
                (stored,) = [m for m in messages if m.id == "mc:repair:1:1"]
                assert stored.type == "human" and "sdks" in stored.text
            else:
                unit = walk.reply(walk.request("run_units", {"run_id": run}))["units"][1]
                assert unit["status"] == "cancelled" and unit["reason"] == "upstream_not_accepted"
                if name == "ac5a":
                    (reply,) = [
                        row
                        for row in rows
                        if row["kind"] == "message" and row["facts"]["role"] == "agent"
                    ]
                    assert (
                        reply["state"] == "closed"
                        and opened(walk, run, reply) == b"I can't help with that."
                    )


def verify_fit():
    fields = {"stage": "/workflow/stages/scan"}
    with configured(FIXTURES / "seed_f0"):
        f0 = (MANIFESTS / "f0.yaml").read_bytes()
        reply = api("workflow_fit", f0, **fields).json()["reply"]
        (line,) = reply["lines"]
        assert (line["provider"], line["outcome"], line["refusals"]) == (
            "provider:deep_agents@0.7.43",
            "fits",
            [],
        )
        assert not reply["refusals"] and len(json.dumps(reply, ensure_ascii=False)) <= 2000
        assert reply["table_version"] == check(f0)["read_at"]["provider_table_version"]
        document = yaml.safe_load(f0)
        document["workflow"]["stages"][0]["outputs"].append(
            {"name": "patch", "form": "code_change"}
        )
        data = yaml.safe_dump(document).encode()
        (refused,) = api("workflow_fit", data, **fields).json()["reply"]["lines"]
        refusals = check(data)["refusals"]
        assert refused["outcome"] == "refused"
        for fitted, checked in zip(refused["refusals"], refusals, strict=True):
            # Check stores each compiler refusal in custody. Its detail pointer names
            # exactly the fields the read-only fit presented for the same stage.
            detail = {key: value for key, value in fitted.items() if key != "detail_ref"}
            assert {**detail, "detail_ref": hash_bytes(write_canonical(detail))} == checked
        assert any(
            f["code"] == "CELL_NOT_QUALIFIED" and "return_code_change" in str(f) for f in refusals
        )
        missing = api("workflow_fit", f0, stage="/workflow/stages/report").json()
        assert missing["refusals"][0]["code"] == "STAGE_NOT_FOUND" and not missing.get("reply")


def verify_profile(directory):
    seed = directory / "seed"
    shutil.copytree(FIXTURES / "seed_f0", seed)
    manifest = fixture_files(directory, seed, "ac8")
    with configured(seed):
        walk = LaunchWalk(manifest, {"topic": "agent SDKs"}, fixture_agent())
        seal = launch(walk)
        wait_for_end(walk, seal)
        run = seal["run_id"]
        placements = json.loads(opened(walk, run, lines(walk, run, "scan")[0]))["placements"]
        middleware = json.loads((PACKAGE / "reference/middleware.json").read_bytes())
        kernel = [
            "CommandBoundaryMiddleware",
            "RecorderMiddleware",
            "BudgetMiddleware",
            "ToolApprovalMiddleware",
            "SubagentCeilingMiddleware",
            "SubmitMiddleware",
        ]
        middleware.remove("<skills>")  # The built-in profile has no attached skill.
        middleware[middleware.index("<window_keeper>")] = "SummarizationMiddleware"
        at = middleware.index("<mission_control>")
        middleware[at : at + 1] = kernel
        tools = json.loads((PACKAGE / "reference/tools.json").read_bytes())
        tools[tools.index("<mission_control>")] = "submit_output"
        for where, expected, prefix in [
            ("tools", tools, "tool:"),
            ("middleware", middleware, "middleware:"),
        ]:
            assert [p["part"] for p in placements if p["where"] == where] == [
                prefix + name for name in expected
            ]
        (profile,) = [p for p in placements if p["where"] == "harness_profile"]
        assert profile == {
            "where": "harness_profile",
            "part": "harness_profile",
            "hash": hash_bytes(write_canonical("mission_control")),
        }


async def session_rows(walk, run, stage):
    tenant = yaml.safe_load(
        await asyncio.to_thread(Path(walk.env["MC_INSTALLATION_FILE"]).read_bytes)
    )["tenant"]
    unit = UnitRef(UUID(tenant["id"]), tenant["application"], UUID(run), stage, 1)
    async with real_provider(walk.env, unit) as fixture:
        return comparable_entries(await fixture.entries(1))


def verify_tracing():
    log = find_generated_folder(ROOT) / "logs/work.log"
    proxy = "http://127.0.0.1:1"
    proxy_env = {
        "HTTP_PROXY": proxy,
        "HTTPS_PROXY": proxy,
        "ALL_PROXY": proxy,
        "NO_PROXY": "localhost,127.0.0.1,::1",
    }
    with configured(FIXTURES / "seed_f0"):
        logs = []
        for trace in ({}, {"LANGSMITH_TRACING": "true", "LANGSMITH_API_KEY": "fixture"}):
            env = {**proxy_env, **trace}
            settings = [arg for key, value in env.items() for arg in ("--set", f"{key}={value}")]
            offset = log.stat().st_size
            with pytest.MonkeyPatch.context() as environment:
                for key in tuple(os.environ):
                    if key.startswith(("LANGSMITH_", "LANGCHAIN_")):
                        environment.delenv(key)
                start = run_dev("restart", "work", *settings)
            assert start.returncode == 0, start.stderr
            walk = LaunchWalk(MANIFESTS / "f0.yaml", {"topic": "agent SDKs"}, fixture_agent())
            seal = launch(walk)
            wait_for_end(walk, seal)
            with log.open("rb") as stream:
                stream.seek(offset)
                assert not re.search(
                    rb"connection refused|failed to connect|WinError 10061",
                    stream.read(),
                    re.IGNORECASE,
                )
            logs.append(
                [
                    asyncio.run(session_rows(walk, seal["run_id"], stage))
                    for stage in ("scan", "summarize")
                ]
            )
        assert logs[0] == logs[1]
