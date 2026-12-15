"""Exercise byte-preserving delivery through the installed graph, locally and without a key."""

import base64
import json
from dataclasses import replace
from importlib.metadata import version
from types import SimpleNamespace

import pytest
from tests.conformance.deep_agents.cell_evidence import (
    EVIDENCE,
    SUITES,
    SessionRecording,
    case_source,
    verify_report,
)
from tests.conformance.providers.test_scripted_submission import case, kinds, submit

from mission_control.adapters.providers.deep_agents.checkpoint_store import config_for
from mission_control.adapters.providers.deep_agents.session_files import raw_of
from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.application.ports.sandbox_provisioner_port import FileOut
from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.engine.sealed_plan import PlanEntry, PlanSource
from mission_control.domain.sandbox.sandbox_configuration import SandboxConfig

PIXEL = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
PATH = "/inputs/photo/source"


class LocalFiles:
    """ContractSandbox transport limited to the exact fixture path."""

    def __init__(self, path, damaged):
        self.path = path
        self.damaged = damaged
        self.ref = SimpleNamespace(id="local")

    def put_files(self, files):
        assert files == [(PATH, PIXEL)]
        self.path.write_bytes(b"changed" if self.damaged else files[0][1])
        return [None]

    def get_files(self, paths):
        assert paths == [PATH]
        return [FileOut(PATH, self.path.read_bytes(), None)]


async def exercise(placement, handle=None):
    fixture = case([submit()])
    digest = hash_bytes(PIXEL)
    fixture.custody.blobs[digest] = PIXEL
    source = PlanSource(
        "inputs.source", None, None, "source", digest, len(PIXEL), "image/png", placement
    )
    plan = replace(
        fixture.plan,
        entries=(PlanEntry("photo", "from", None, (source,)),),
        verified_delivery=True,
    )
    if handle:
        fixture.adapter.sandboxes = SimpleNamespace(handle=lambda unit, ref: handle)
        fixture.cfg = replace(
            fixture.cfg,
            sandbox=SandboxConfig("local", "none", "test", (), hash_bytes(b"local"), "small"),
        )
    spec = await fixture.adapter.materialize(
        fixture.cfg,
        replace(fixture.comp, verified_delivery=True),
        handle.ref if handle else None,
        fixture.unit,
        1,
    )
    delivery = await fixture.adapter.deliver(spec, plan)
    fixture.ctx.delivery = delivery.document
    (item,) = json.loads(fixture.custody.blobs[delivery.document])["items"]
    assert item["hash"] == digest and item["placement"] == placement
    assert item["path"] == (None if placement == "inline" else PATH)
    recording = SessionRecording()
    if handle and handle.damaged:
        with recording.observe(), pytest.raises(ProviderRefused, match="INPUT_LOST"):
            await fixture.adapter.drive(spec.ref, spec, fixture.ctx)
        assert not recording.requests and "plan_delivered" not in kinds(fixture)
        return
    with recording.observe():
        result = await fixture.adapter.drive(spec.ref, spec, fixture.ctx)
    assert result.end == "complete" and kinds(fixture).count("plan_delivered") == 1
    state = await spec.native.aget_state(config_for(spec.ref.handle["thread_id"]))
    files = state.values.get("files", {})
    if handle or placement == "inline":
        assert PATH not in files
    else:
        assert raw_of(files[PATH]) == PIXEL
    if handle:
        assert handle.path.exists() == (placement != "inline")
        if handle.path.exists():
            assert handle.path.read_bytes() == PIXEL
    content = state.values["messages"][0].content
    request = next(msg for msg in recording.requests[0] if msg["type"] == "human")
    assert request["content"] == content
    if placement == "file":
        assert content == f"File photo: {PATH}" and "block" not in item
    else:
        assert item["block"] == "image"
        (block,) = [part for part in content if part["type"] == "image"]
        assert block["mime_type"] == "image/png" and base64.b64decode(block["base64"]) == PIXEL
        assert (PATH in str(content)) == (placement == "both")
    stored = [data for data in fixture.custody.blobs.values() if data != PIXEL]
    assert all(base64.b64encode(PIXEL) not in data for data in stored)
    assert any(
        json.loads(body).get("item") == item for body in stored if body.startswith(b'{"item":')
    )


async def verify(tmp_path, *, record=False):
    cases = {}
    for placement in ("file", "inline", "both"):
        for target in ("state", "sandbox"):
            name = f"{placement}_{target}"
            handle = LocalFiles(tmp_path / name, False) if target == "sandbox" else None
            await exercise(placement, handle)
            cases[name] = {"placement": placement, "target": target}
    await exercise("both", LocalFiles(tmp_path / "changed", True))
    cases["changed_file_refused"] = {"placement": "both", "target": "sandbox", "damaged": True}
    source = case_source("receive_binary/test_delivery.py")
    verify_report(
        SUITES / "receive_binary",
        "receive_binary",
        {
            name: {**inputs, "source": source, "hash": hash_bytes(PIXEL)}
            for name, inputs in cases.items()
        },
        version("deepagents"),
        EVIDENCE / "receive_binary.json",
        record=record,
        observations={"model": "scripted", "sandbox_transport": "local temporary files"},
    )


async def test_binary_delivery(tmp_path):
    await verify(tmp_path)
