"""2026-12-14 (John): a stage's schema workspace, `environment.sandbox.schema_workspace`.

The setting is read into the sealed sandbox, a configuration without it keeps its bytes (and so
its hash), a bundle is read strictly, the cutter is the database contract's own and cuts the same
bytes twice, and the work process reads the slice only from custody by the sealed digest.
"""

import asyncio
import hashlib
import json
import os
import shutil
from pathlib import Path
from uuid import uuid4

import pytest

from mission_control.adapters.local.contract_schema_cutter import ContractSchemaCutter
from mission_control.adapters.providers.deep_agents.schema_tool import schema_files
from mission_control.application.ports.blob_custody_port import BlobLost
from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.application.ports.schema_workspace_port import SchemaSliceUnavailable
from mission_control.domain.engine.canonical_json import encode_value
from mission_control.domain.sandbox.sandbox_configuration import sandbox_lines, stage_sandbox
from mission_control.domain.sandbox.schema_workspace import (
    SCHEMA_ROOT,
    SchemaWorkspace,
    read_bundle,
    schema_note,
)

CONTRACT = Path(
    os.environ.get(
        "MC_SCHEMA_WORKSPACE_DIR",
        Path(__file__).resolve().parents[5] / "aiengineer" / "agent-engineer-db-contract",
    )
)


def bundle(files: dict[str, str]) -> bytes:
    manifest = {"build": {"contract_version": "0.15.0", "workspace_fingerprint": "sha256:ab"}}
    return json.dumps(
        {"format": "contract-schema-workspace-bundle/1", "manifest": manifest, "files": files}
    ).encode()


def test_the_setting_is_sealed_and_its_absence_changes_no_byte() -> None:
    plain = stage_sandbox({})
    assert plain.schema_workspace is None
    assert "schema_workspace" not in encode_value(plain)
    asked = stage_sandbox({"schema_workspace": {"scope": "db-aware-research"}})
    assert asked.schema_workspace == SchemaWorkspace("db-aware-research", "auto")
    tool = stage_sandbox({"schema_workspace": {"scope": "research", "mode": "tool"}})
    assert tool.schema_workspace == SchemaWorkspace("research", "tool")
    assert encode_value(tool)["schema_workspace"] == {"scope": "research", "mode": "tool"}
    assert any("by calling `schema_workspace`" in line for line in sandbox_lines(tool, "s"))
    assert any(f"under `{SCHEMA_ROOT}`" in line for line in sandbox_lines(asked, "s"))


@pytest.mark.parametrize(
    "files",
    [{}, {"/abs.md": "x"}, {"a/../b.md": "x"}, {"a\\b.md": "x"}, {"a//b.md": "x"}, {"a.md": 1}],
)
def test_a_bundle_is_read_strictly(files: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        read_bundle(bundle(files))  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        read_bundle(b'{"format": "other", "files": {"a.md": "x"}}')


def test_the_note_says_where_and_how() -> None:
    sealed = SchemaWorkspace("research", "tool", "sha256:00", 3, "0.15.0", "sha256:ab")
    assert "call the tool `schema_workspace`" in schema_note(sealed, placed=False)
    assert f"is in your sandbox under {SCHEMA_ROOT}" in schema_note(sealed, placed=True)


class Custody:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}

    def keep(self, data: bytes) -> str:
        digest = "sha256:" + hashlib.sha256(data).hexdigest()
        self.blobs[digest] = data
        return digest

    async def get(self, tenant: object, digest: str) -> bytes:
        if digest not in self.blobs:
            raise BlobLost(digest, "absent")
        return self.blobs[digest]


def test_the_work_process_reads_the_slice_only_by_its_sealed_digest() -> None:
    custody = Custody()
    digest = custody.keep(bundle({"START_HERE.md": "start", "domains/evidence.md": "evidence"}))
    sealed = SchemaWorkspace("research", "auto", digest, 2, "0.15.0", "sha256:ab")
    files = asyncio.run(schema_files(custody, uuid4(), sealed))  # type: ignore[arg-type]
    assert files == {
        f"{SCHEMA_ROOT}/START_HERE.md": {"content": "start", "encoding": "utf-8"},
        f"{SCHEMA_ROOT}/domains/evidence.md": {"content": "evidence", "encoding": "utf-8"},
    }
    with pytest.raises(ProviderRefused) as unsealed:
        asyncio.run(schema_files(custody, uuid4(), SchemaWorkspace("research")))  # type: ignore[arg-type]
    assert unsealed.value.code == "CONFIGURATION_CHANGED"
    lost = SchemaWorkspace("research", "auto", "sha256:" + "0" * 64)
    with pytest.raises(ProviderRefused) as gone:
        asyncio.run(schema_files(custody, uuid4(), lost))  # type: ignore[arg-type]
    assert gone.value.code == "INPUT_LOST"


@pytest.mark.skipif(
    not (CONTRACT / "workspace-scopes").is_dir() or shutil.which("node") is None,
    reason="needs the database contract checkout and node",
)
def test_the_contract_cutter_cuts_the_same_slice_twice() -> None:
    cutter = ContractSchemaCutter(CONTRACT)
    assert {"db-aware-research", "research", "ingestion-author"} <= cutter.scopes()
    first = asyncio.run(cutter.slice("db-aware-research"))
    assert asyncio.run(cutter.slice("db-aware-research")) == first
    read = read_bundle(first)
    assert "START_HERE.md" in read.files and "manifest.json" in read.files
    assert read.contract and read.fingerprint.startswith("sha256:")
    with pytest.raises(SchemaSliceUnavailable):
        asyncio.run(cutter.slice("no-such-scope"))
