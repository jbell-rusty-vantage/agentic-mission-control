"""Exercise the manifest, launch seal, model capabilities and pinned SDKs without a network."""

import base64
from dataclasses import replace
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4
from zipfile import ZipFile

import pytest
from langchain_core.messages import HumanMessage
from tests.conformance.deep_agents.receive_binary.test_delivery import PIXEL, LocalFiles
from tests.conformance.providers.test_scripted_submission import Custody, case
from tests.tables.compiler.file_catalog import SeedCatalog
from tests.tables.compiler.test_compiler_table import gather_world, write_seed

from mission_control.adapters.providers.deep_agents.delivery import opening
from mission_control.adapters.providers.deep_agents.input_media import (
    media_block,
    record_text,
    validate_inline,
)
from mission_control.adapters.providers.deep_agents.model_factory import model_factory
from mission_control.application.launch.seal_preparation import InvalidInputs, prepare_seal
from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.application.workflow.draft_compiler import Submission
from mission_control.application.workflow.provider_source import (
    SHIPPED_PROVIDER_TABLE_DIR,
    read_provider_table,
)
from mission_control.domain.agents.agent_configuration import parse_agent_config
from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.engine.compiler import Compiler, release_registries
from mission_control.domain.engine.compiler.media_blocks import MAX_MEDIA_BYTES
from mission_control.domain.engine.expressions import CelExpressionEvaluator
from mission_control.domain.engine.scheduler.decisions import Admit
from mission_control.domain.engine.sealed_plan import seal_plan
from mission_control.domain.launch.launch_types import LaunchSettings
from mission_control.domain.launch.run_configuration import input_bytes
from mission_control.domain.search.provider_table import ProviderTableReader

SAMPLE = b"""manifest_version: 1
workflow:
  key: sample
  transfer: {profile: "transfer_profile:standard@1"}
  environment: {provider: "provider:deep_agents@0.7.43", model: "model:default@1"}
  inputs: [{name: photo, form: file, media_type: image/png, max_bytes: 256}]
  stages:
    - key: scan
      kind: agent
      instruction: Describe this photo.
      inputs: [{name: evidence, from: inputs.photo, placement: both}]
      outputs: [{name: report, form: text, media_type: text/plain, max_bytes: 128}]
"""

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
OPENAI = {
    "kind": "vendor",
    "model": "offline",
    "key": "offline",
    "vendor": "openai",
    "features": {"image_inputs": "native"},
}
RESPONSES = {**OPENAI, "api": "responses"}
ANTHROPIC = {**OPENAI, "vendor": "anthropic"}
AUDIO = {**OPENAI, "features": {"audio_inputs": "native"}}


def document(member):
    buf = BytesIO()
    with ZipFile(buf, "w") as package:
        package.writestr(member, "<document/>")
    return buf.getvalue()


async def compile_sample(tmp_path, manifest, *, model=None, seed=None):
    if seed is None:
        seed = {"seed_files": {"model/default@1.yaml": model}} if model else {}
    catalog = SeedCatalog(write_seed(tmp_path, seed))
    table = await ProviderTableReader(read_provider_table(SHIPPED_PROVIDER_TABLE_DIR)).read_cells(
        ["provider:deep_agents"]
    )
    compiler = Compiler(release_registries(), CelExpressionEvaluator())
    world = gather_world(compiler, manifest, catalog, table)
    drafted = compiler.compile(manifest, world, "draft")
    if not drafted.lock:
        return catalog, drafted
    locked = gather_world(compiler, manifest, catalog, table, drafted.lock)
    result = compiler.compile(manifest, locked, "locked")
    assert result.graph and result.graph.hash == drafted.graph.hash, result.refusals
    return catalog, drafted


async def test_file_launch_to_sealed_opening(tmp_path):
    catalog, compiled = await compile_sample(tmp_path, SAMPLE)
    assert compiled.graph and compiled.lock, compiled.refusals
    stage = compiled.graph.stages["scan"]
    assert stage.bindings[0].placements == ("both",)
    submission = Submission(
        hash_bytes(SAMPLE), compiled.lock, compiled.graph, compiled, None, uuid4(), uuid4()
    )
    fixture = case([])
    blobs = Custody()

    async def launch(value):
        return await prepare_seal(
            submission,
            SAMPLE,
            {"photo": value},
            SimpleNamespace(tenant=fixture.unit.tenant, catalog_viewer=uuid4()),
            fixture.unit.run_id,
            "2026-12-14",
            LaunchSettings("test", "localhost", "test", "1", "test"),
            catalog,
            blobs,
            AsyncMock(return_value=None),
        )

    for invalid in ("C:/private.png", {"base64": "a==="}, {"url": "https://example.org"}):
        assert await launch(invalid) == InvalidInputs((("schema", "photo"),))
    assert await launch({"base64": "AAAA" * 90}) == InvalidInputs((("too_large", "photo"),))
    assert not blobs.blobs
    data = {"base64": base64.b64encode(PIXEL).decode()}
    sealed = await launch(data)
    assert "first message and as the file /inputs/evidence/photo" in str(sealed.plan.leaves)
    (source,) = sealed.config.per_run.inputs
    assert (source.hash, source.size, source.media_type) == (
        hash_bytes(PIXEL),
        len(PIXEL),
        "image/png",
    )
    assert input_bytes(data)[1] == "application/json"
    plan = seal_plan(
        stage,
        Admit("scan", 1, 2, "agent"),
        (),
        {},
        {"photo": source},
        check_input_presence=True,
        describe_inputs=True,
        graph_stages={"scan": stage},
    )
    fixture.custody.blobs.update(blobs.blobs)
    config = sealed.config.stable.stages["scan"].configuration_hash
    fixture.cfg = parse_agent_config(blobs.blobs[config])
    handle = LocalFiles(tmp_path / "file", False)
    fixture.adapter.sandboxes = SimpleNamespace(handle=lambda unit, ref: handle)
    fixture.comp = replace(fixture.comp, hash=plan.hash, verified_delivery=True)
    spec = await fixture.adapter.materialize(fixture.cfg, fixture.comp, handle.ref, fixture.unit, 1)
    delivered = await fixture.adapter.deliver(spec, plan)
    content, files = await opening(fixture.custody, spec.ref, delivered.document)
    assert content[1]["base64"] == data["base64"]
    assert files["/inputs/evidence/photo"]["content"] == data["base64"]
    assert source.hash in record_text(content) and data["base64"] not in record_text(content)


@pytest.mark.parametrize(
    ("before", "after", "code"),
    [
        (b"image/png", b"application/zip", "PLACEMENT_NOT_ALLOWED"),
        (b"max_bytes: 256", b"max_bytes: 65537", "PLACEMENT_NOT_ALLOWED"),
        (
            b"kind: agent",
            b"kind: agent\n      context: {budget: {inputs_inline: 63}}",
            "INLINE_OVER_BUDGET",
        ),
        (b"placement: both", b"placement: inline, needs: {opened: true}", "PLACEMENT_NOT_ALLOWED"),
    ],
)
async def test_compile_refusals(tmp_path, before, after, code):
    _, compiled = await compile_sample(tmp_path, SAMPLE.replace(before, after))
    assert code in {item.code for item in compiled.refusals}


async def test_cannot_inline_images_for_text_model(tmp_path):
    model = """ref: "model:default@1"
body: {kind: vendor, vendor: openai, features: {image_inputs: absent}}
"""
    _, compiled = await compile_sample(tmp_path, SAMPLE, model=model)
    assert "PLACEMENT_NOT_ALLOWED" in {item.code for item in compiled.refusals}


@pytest.mark.parametrize(
    ("media", "placement", "expected"),
    [
        ("image/png", "", "file"),
        ("application/zip", ", placement: file", "file"),
        ("text/plain", ", placement: both", "both"),
        (DOCX, ", placement: inline", "inline"),
    ],
)
async def test_file_contents_enter_context_only_by_request(tmp_path, media, placement, expected):
    manifest = SAMPLE.replace(b"image/png", media.encode()).replace(
        b", placement: both", placement.encode()
    )
    _, compiled = await compile_sample(tmp_path, manifest)
    assert compiled.graph, compiled.refusals
    assert compiled.graph.stages["scan"].bindings[0].placements == (expected,)


def test_text_file_accepts_utf8_and_refuses_malformed_data():
    assert input_bytes("café", media_type="text/markdown") == ("café".encode(), "text/markdown")
    with pytest.raises(ValueError, match="noncanonical"):
        input_bytes({"base64": "AB=="}, media_type="image/png")
    with pytest.raises(UnicodeDecodeError):
        input_bytes({"base64": "/w=="}, media_type="text/plain")


@pytest.mark.parametrize(
    ("model", "media", "data", "wire_type"),
    [
        (OPENAI, "image/png", PIXEL, "image_url"),
        (ANTHROPIC, "image/png", PIXEL, "image"),
        (RESPONSES, "image/png", PIXEL, "input_image"),
        (RESPONSES, DOCX, document("word/document.xml"), "input_file"),
        (OPENAI, "application/pdf", b"%PDF-1.4\n%%EOF", "file"),
        (ANTHROPIC, "application/pdf", b"%PDF-1.4\n%%EOF", "document"),
        (AUDIO, "audio/wav", b"RIFF....WAVE", "input_audio"),
        (AUDIO, "audio/mpeg", b"ID3....", "input_audio"),
    ],
)
async def test_model_payloads(model, media, data, wire_type):
    kind = validate_inline(data, media, model, MAX_MEDIA_BYTES)
    block = media_block({"binding": "brief", "block": kind, "media_type": media}, data)
    fixture = case([])
    adapter = model_factory(
        model,
        "scan",
        False,
        keys={"offline": "offline"},
        vendor_models=fixture.adapter._vendor_models,
    )
    try:
        payload = adapter._get_request_payload([HumanMessage(content=[block])])
        messages = payload.get("input", payload.get("messages"))
        sent = messages[0]["content"][0]
        assert sent["type"] == wire_type
        assert base64.b64encode(data).decode() in str(sent)
        if media == DOCX:
            assert sent["filename"] == "brief.docx"
        if media == "audio/mpeg":
            assert sent["input_audio"]["format"] == "mp3"
    finally:
        await fixture.adapter.aclose()


@pytest.mark.parametrize(
    ("model", "media", "data", "reason"),
    [
        (OPENAI, DOCX, document("word/document.xml"), "unsupported"),
        (ANTHROPIC, DOCX, document("word/document.xml"), "unsupported"),
        (RESPONSES, DOCX, document("xl/workbook.xml"), "signature"),
        (RESPONSES, DOCX, b"PK\x03\x04invalid", "signature"),
        (OPENAI, "audio/wav", b"RIFF....WAVE", "unsupported"),
        (OPENAI, "image/png", b"wrong", "signature"),
        (OPENAI, "text/plain", b"\xff", "utf8"),
        (OPENAI, "image/png", PIXEL * 5, "size"),
    ],
)
def test_media_refusals(model, media, data, reason):
    with pytest.raises(ProviderRefused, match="INPUT_MEDIA_INVALID") as refused:
        validate_inline(data, media, model, 256)
    assert refused.value.reason == reason
