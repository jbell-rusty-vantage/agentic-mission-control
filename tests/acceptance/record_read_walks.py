"""07 record fixtures and assertions against the installed API, worker and custody bucket."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import time
from collections import defaultdict
from contextlib import asynccontextmanager, contextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

import httpx
import yaml
from tests.acceptance.engine_walk import configured, fixture_agent, launch, wait_for_end
from tests.acceptance.launch_walk import LaunchWalk
from tests.acceptance.test_01_architecture import (
    bearer,
    mcp,
    mint_credential,
    missionctl,
    owner_token,
    read_issuer_key,
    stack_module,
)
from tests.acceptance.test_03_manifest_and_compiler import FIXTURES

from mission_control.adapters.postgres.scope import AsyncpgLoginPool, Scope
from mission_control.adapters.postgres.wrappers import functions, reads
from mission_control.bootstrap.process_settings import read_settings
from mission_control.bootstrap.serving import build_object_storage
from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.record.entry_kinds import ENTRY_KINDS, key_text
from mission_control.domain.surface.edge_types import TenantId


def planted():
    return "sk-" + "x" * 40


@contextmanager
def record_fixture(number):
    with TemporaryDirectory() as temporary:
        folder = Path(temporary)
        seed = folder / "seed"
        shutil.copytree(FIXTURES / "seed_f0", seed)
        item = yaml.safe_load((seed / "model/default@1.yaml").read_bytes())
        item["ref"] = ref = f"model:record-ac-{number}@1"
        manifest = yaml.safe_load((FIXTURES / "manifests/f0.yaml").read_bytes())
        manifest["workflow"]["environment"]["model"] = ref
        scripts = item["body"]["scripts"]
        if number in (2, 4):
            # The two bodies must have distinct hashes in the independent failure walk.
            content = list(("a" if number == 2 else "b") * 50000)
            for index in (100, 30000):
                content[index - 1 : index + len(planted()) + 1] = " " + planted() + " "
            reply = scripts["summarize"]["replies"][0]
            reply["tool_calls"][0]["args"]["value"] = "".join(content)
            if number == 4:
                reply["hold"] = {"name": "answered", "at": "after_tool", "tool": "submit_output"}
        if number == 7:
            # The worker ends as soon as no output is owed. Keep one output owed through turn 79.
            outputs = manifest["workflow"]["stages"][0]["outputs"]
            outputs.append({"name": "done", "form": "text", "media_type": "text/plain"})
            first = scripts["scan"]["replies"][0]
            replies = [deepcopy(first) for _ in range(80)]
            replies[-1]["tool_calls"][0]["args"].update(output="done", value="done")
            scripts["scan"]["replies"] = replies
        (seed / "model" / f"record-ac-{number}@1.yaml").write_text(
            yaml.safe_dump(item), encoding="utf-8"
        )
        path = folder / "manifest.yaml"
        path.write_text(yaml.safe_dump(manifest), encoding="utf-8")
        with configured(seed, folder):
            yield LaunchWalk(path, {"topic": "agent SDKs"}, fixture_agent()), folder


def run_f0(walk):
    seal = launch(walk)
    wait_for_end(walk, seal)
    return seal["run_id"]


def chars(reply):
    return len(json.dumps(reply, ensure_ascii=False, separators=(",", ":")))


def pages(walk, run_id, address="", limit=100, budget=32000):
    fields = {"run_id": run_id, "address": address, "limit": limit, "budget": budget}
    with httpx.Client(base_url=walk.url, headers=bearer(walk.agent), timeout=45) as client:
        while True:
            page = walk.reply(client.post("/v1/reads/run_entries", json=fields))
            assert page["chars"] == chars(page)
            assert page["over_budget"] == (chars(page) > budget)
            if page["over_budget"]:
                assert len(page["entries"]) == 1
            assert len(page["entries"]) <= limit
            if "after" in fields:
                assert (page["sessions"], page["sessions_more"]) == ([], 0)
            yield page
            if page["next"] is None:
                break
            assert page["next"] == page["entries"][-1]["position"] > fields.get("after", 0)
            fields["after"] = page["next"]


def entries(walk, run_id, address=""):
    return [line for page in pages(walk, run_id, address) for line in page["entries"]]


def open_text(walk, run_id, line, limit=8000, redacted=False):
    pieces = []
    offset = 0
    while True:
        fields = {"run_id": run_id, "address": line["address"], "offset": offset, "limit": limit}
        reply = walk.reply(walk.request("run_entry", fields))
        assert reply["chars"] == chars(reply)
        assert reply["redacted"] is redacted
        piece = reply["text"].encode()
        assert reply["base64"] is None and len(piece) <= limit
        assert reply["hash"] == line["body"]["hash"] and reply["offset"] == offset
        pieces.append(piece)
        offset += len(piece)
        if reply["next"] is None:
            assert offset == reply["size"]
            return b"".join(pieces)
        assert reply["next"] == offset


def read_f0(walk, run_id):
    for operation, address, reason in (
        ("run_entry", "not//an/address", "not_entry"),
        ("run_entry", "scan/attempt:1/session:1", "not_entry"),
        ("run_entries", "not//an/address", "grammar"),
        ("run_entries", "scan/attempt:1/session:1/entry:1", "entry_address"),
    ):
        response = walk.request(operation, {"run_id": run_id, "address": address})
        (refusal,) = response.json()["refusals"]
        assert (refusal["code"], refusal["reason"]) == ("ADDRESS_INVALID", reason)
    result = list(pages(walk, run_id))
    sessions = ["scan/attempt:1/session:1", "summarize/attempt:1/session:1"]
    assert result[0]["sessions"] == sessions and result[0]["sessions_more"] == 0
    lines = [line for page in result for line in page["entries"]]
    positions = [line["position"] for line in lines]
    assert positions == sorted(set(positions))
    by_session = defaultdict(list)
    for line in lines:
        session, number = line["address"].rsplit("/entry:", 1)
        assert session in sessions and int(number) == line["seq"]
        by_session[session].append(line)
        spec = ENTRY_KINDS[line["kind"]]
        assert spec.built and line["kind_version"] == 1
        assert (line["state"], line["trust"], line["filled_in"], line["reopened"]) == (
            "closed",
            "inside",
            False,
            0,
        )
        assert all(line[field] is None for field in ("data_class", "level", "terms"))
        facts = set(line["facts"])
        assert {f.name for f in spec.facts if f.required} <= facts <= {f.name for f in spec.facts}
    for group in by_session.values():
        (submission,) = [
            r["facts"]["call_id"]
            for r in group
            if r["kind"] == "tool_call" and r["facts"]["tool"] == "submit_output"
        ]
        for line in group:
            (names,) = ENTRY_KINDS[line["kind"]].key_parts
            fields = {"attempt": 1, "session": 1, "call_id": submission, **line["facts"]}
            if line["kind"] == "point":
                handle = fields["handle"]
                fields.update(
                    namespace=handle["checkpoint_ns"], checkpoint_id=handle["checkpoint_id"]
                )
            if line["kind"] == "plan_delivered":
                fields["delivery_hash"] = line["body"]["hash"]
            assert key_text(line["kind"], tuple(fields[name] for name in names)) == line["key"]
        assert [row["seq"] for row in group] == list(range(1, len(group) + 1))
        assert len({row["key"] for row in group}) == len(group)
        assert [r["kind"] for r in group[:2]] == ["session_started", "plan_delivered"]
        assert group[-1]["kind"] == "session_ended"
    scan = by_session[sessions[0]]
    point = next(row for row in scan if row["kind"] == "point" and row["body"] is None)
    (refusal,) = walk.request("run_entry", {"run_id": run_id, "address": point["address"]}).json()[
        "refusals"
    ]
    assert (refusal["code"], refusal["reason"]) == ("ENTRY_NOT_FOUND", "no_body")
    assert entries(walk, run_id, sessions[0]) == scan
    config = json.loads(open_text(walk, run_id, scan[0]))
    assert {"pins", "model", "placements"} <= config.keys()
    (output,) = (r for r in scan if r["kind"] == "output_submitted")
    content = open_text(walk, run_id, output)
    assert hash_bytes(content) == output["body"]["hash"] and json.loads(content)["sdk_count"] == 1
    token = owner_token(walk.env)

    def mcp_read(name, fields):
        response = mcp(
            walk.env,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": name, "arguments": fields},
            },
            token,
        )
        result = response.json()["result"]["structuredContent"]
        assert "reply" in result, result
        return result["reply"]

    fields = {"run_id": run_id, "address": "", "limit": 10, "budget": 32000}
    mcp_entries = []
    for expected in pages(walk, run_id, limit=10):
        page = mcp_read("run_entries", fields)
        assert page == expected
        mcp_entries.extend(page["entries"])
        fields["after"] = page["next"]
    assert len(mcp_entries) > 10 and fields["after"] is None
    assert mcp_entries == lines
    for group in by_session.values():
        (submitted,) = [row for row in group if row["kind"] == "output_submitted"]
        pieces = []
        fields = {"run_id": run_id, "address": submitted["address"], "limit": 2000, "offset": 0}
        while True:
            opened = mcp_read("run_entry", fields)
            assert opened == walk.reply(walk.request("run_entry", fields))
            pieces.append(opened["text"])
            if opened["next"] is None:
                break
            assert opened["next"] > fields["offset"]
            fields["offset"] = opened["next"]
        assert hash_bytes("".join(pieces).encode()) == submitted["body"]["hash"]
    fields = {"run_id": run_id, "address": sessions[0]}
    expected = walk.reply(walk.request("run_entries", fields))
    cli = missionctl("run", "entries", "--run-id", run_id, "--address", sessions[0], "--json")
    assert cli.returncode == 0, cli.stderr
    assert json.loads(cli.stdout)["reply"] == expected


@asynccontextmanager
async def storage(env):
    settings = read_settings("api", env)
    tenant = yaml.safe_load(settings.path("MC_INSTALLATION_FILE").read_bytes())["tenant"]
    scope = Scope(TenantId(UUID(tenant["id"])), tenant["application"])
    pool = AsyncpgLoginPool("mc_api", settings.login_url("mc_api"))
    custody, _, close = build_object_storage("api", settings, pool)
    try:
        yield custody, scope, pool
    finally:
        await close()
        await pool.close()


async def object_of(env, line, delete=False):
    async with storage(env) as (custody, scope, _):
        digest = line["body"]["hash"]
        digits = digest.removeprefix("sha256:")
        key = f"{scope.application}/{scope.tenant}/sha256/{digits[:2]}/{digits}"
        client = await custody.store._open()
        args = {"Bucket": env["MC_OBJECT_STORAGE_BUCKET"], "Key": key}
        if delete:
            await client.delete_object(**args)
            return None
        head = await client.head_object(**args)
        assert head["ContentType"] == line["body"]["media_type"] and head["Metadata"] == {}
        data = await custody.store.get_object(key)
        assert (
            hash_bytes(data) == digest
            and len(data) == head["ContentLength"] == line["body"]["size"]
        )
        return data, head["LastModified"]


async def multipart(env):
    async with storage(env) as (custody, scope, _):
        digest = hashlib.sha256()

        async def chunks():
            for _ in range(17):
                chunk = os.urandom(1 << 20)
                digest.update(chunk)
                yield chunk

        stored = await custody.put(scope.tenant, chunks(), "application/octet-stream")
        assert stored == "sha256:" + digest.hexdigest()
        data = await custody.get(scope.tenant, stored)
        assert len(data) == 17 << 20 and hash_bytes(data) == stored


def large_lines(walk, run_id):
    result = entries(walk, run_id, "summarize/attempt:1/session:1")
    return [
        next(line for line in result if line["kind"] == kind)
        for kind in ("tool_call", "output_submitted")
    ]


def large_body(walk, first, second, first_modified, caplog):
    tool, output = large_lines(walk, first)
    assert tool["body"]["state"] == "present" and tool["body"]["size"] > 8192
    assert len(tool["excerpt"]) <= 500 and "[redacted:api_key_sk]" in tool["excerpt"]
    raw, _ = asyncio.run(object_of(walk.env, tool))
    assert raw.count(b"[redacted:api_key_sk]") == 2 and planted().encode() not in raw
    for size in (2000, 8000, 32000):
        assert open_text(walk, first, tool, size) == raw
    original, modified = asyncio.run(object_of(walk.env, output))
    assert modified == first_modified
    assert original.count(planted().encode()) == 2
    assert open_text(walk, first, output, 32000, True) == original.replace(
        planted().encode(), b"[redacted:api_key_sk]"
    )
    other_output = large_lines(walk, second)[1]
    assert other_output["body"]["hash"] == output["body"]["hash"]
    assert asyncio.run(object_of(walk.env, other_output))[1] == modified
    with caplog.at_level(logging.INFO, logger="mission_control.adapters.storage.s3_blob_store"):
        asyncio.run(multipart(walk.env))
    assert sum("multipart completed parts=2" in record.message for record in caplog.records) == 1


def bucket_start(stack, env):
    stack.compose("start", "object-storage")
    stack.wait_for("object-storage", lambda: stack.head_bucket(env))


def missing_object(walk, first, second):
    line = large_lines(walk, first)[1]
    fields = {"run_id": first, "address": line["address"]}
    asyncio.run(object_of(walk.env, line, delete=True))

    def refused():
        (refusal,) = walk.request("run_entry", fields).json()["refusals"]
        assert (refusal["code"], refusal["kind"]) == ("BODY_LOST", "needs_person")

    refused()
    for run in (first, second):
        assert large_lines(walk, run)[1]["body"]["state"] == "lost"
    stack = stack_module()
    try:
        stack.compose("stop", "object-storage")
        refused()
    finally:
        bucket_start(stack, walk.env)
    run_f0(walk)
    for run in (first, second):
        assert large_lines(walk, run)[1]["body"]["state"] == "present"
    assert open_text(walk, first, line, 32000, True)


def interrupted_storage(walk, folder):
    seal = launch(walk)
    run_id = seal["run_id"]
    stack = stack_module()
    release = folder / "answered.release"
    log = stack.find_generated_folder(stack.ROOT) / "logs/work.log"
    before = log.stat().st_size
    try:
        until = time.monotonic() + 120
        while not (folder / "answered.reached").exists():
            assert time.monotonic() < until, "after_tool was not reached"
            time.sleep(0.2)
        stack.compose("stop", "object-storage")
        release.touch()
        until = time.monotonic() + 60
        while True:
            tool = next(
                (
                    r
                    for r in entries(walk, run_id, "summarize/attempt:1/session:1")
                    if r["kind"] == "tool_call" and r["state"] == "closed"
                ),
                None,
            )
            if tool:
                break
            assert time.monotonic() < until, "tool call never closed"
            time.sleep(1)
    finally:
        release.touch()
        bucket_start(stack, walk.env)
    wait_for_end(walk, seal)
    assert tool["body"]["state"] == "not_kept" and tool["body"]["size"] > 8192
    assert "[redacted:api_key_sk]" in tool["excerpt"]
    opened = walk.reply(walk.request("run_entry", {"run_id": run_id, "address": tool["address"]}))
    assert (
        opened["state"],
        opened["offset"],
        opened["text"],
        opened["base64"],
        opened["next"],
    ) == ("not_kept", 0, None, None, None)

    async def absent():
        async with storage(walk.env) as (_, scope, pool):
            assert not await reads.blob_state(pool, scope, tool["body"]["hash"])

    asyncio.run(absent())
    with log.open("rb") as file:
        file.seek(before)
        text = file.read().decode(errors="replace")
    diagnostic = (
        f"session body not kept key={tool['key']} hash={tool['body']['hash']} "
        f"size={tool['body']['size']} error=StoreUnavailable"
    )
    assert text.count(diagnostic) == 1
    retries = re.findall(
        r"S3 PutObject try=([123]) fault=\w+ response=\S+ ms=\d+", text[: text.index(diagnostic)]
    )
    assert retries[-3:] == ["1", "2", "3"]


def long_log(walk, run_id):
    session = "scan/attempt:1/session:1"
    reference = [r["position"] for r in entries(walk, run_id, session)]
    assert len(reference) > 300 and reference == sorted(set(reference))
    for limit in (10, 25, 100):
        for budget in (2000, 8000, 32000):
            observed = []
            for page in pages(walk, run_id, session, limit, budget):
                if not observed:
                    assert (page["sessions"], page["sessions_more"]) == ([session], 0)
                observed.extend(row["position"] for row in page["entries"])
            assert observed == reference


def cross_tenant(walk, run_id):
    env = walk.env
    subject = "record-ac-8-" + uuid4().hex
    issuer = read_settings("api", env).issuer

    application = yaml.safe_load(Path(env["MC_INSTALLATION_FILE"]).read_bytes())["tenant"][
        "application"
    ]

    async def create():
        installer = AsyncpgLoginPool(
            "mc_installation", env["MC_DATABASE_URL_ADMIN"], role="mc_installation"
        )
        try:
            peer = await functions.create_tenant(installer, uuid4(), application, subject)
            await functions.put_principal(installer, uuid4(), peer, "person", issuer, subject, None)
        finally:
            await installer.close()

    asyncio.run(create())
    token = mint_credential(
        read_issuer_key(Path(env["MC_ISSUER_KEY_FILE"])),
        issuer,
        subject,
        datetime.now(UTC),
        timedelta(hours=1),
    )
    session = "scan/attempt:1/session:1"
    fields = {"run_id": run_id, "address": session}
    expected = walk.reply(walk.request("run_entries", fields))
    assert expected["entries"]
    for address in ("", session):
        page = walk.reply(walk.request("run_entries", dict(fields, address=address), token=token))
        assert (page["entries"], page["sessions"], page["next"]) == ([], [], None)
    (refusal,) = walk.request(
        "run_entry", dict(fields, address=session + "/entry:1"), token=token
    ).json()["refusals"]
    assert (refusal["code"], refusal["reason"]) == ("ENTRY_NOT_FOUND", "no_entry")
    assert walk.reply(walk.request("run_entries", fields)) == expected
