"""Publish the authorized portion of a stage workspace through ordinary record reads."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import PurePosixPath

from mission_control.application.ports.blob_custody_port import BlobLost, BlobStore
from mission_control.application.ports.provider_port import CollectedOutput
from mission_control.application.record.session_recorder import RecordSink
from mission_control.domain.engine.canonical_json import hash_bytes, write_canonical
from mission_control.domain.json_value import JsonValue
from mission_control.domain.record.entry_types import StoredBody
from mission_control.domain.record.redaction import redact
from mission_control.domain.sandbox.research_workspace import GUIDE_PATH, WorkspaceLayout
from mission_control.domain.surface.edge_types import TenantId

# Bound the work of an inspection independently of declared outputs and continuation.
MAX_FILES = 256
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_TOTAL_BYTES = 32 * 1024 * 1024
INDEX = "workspace-manifest.json"


def _visible(path: str, layout: WorkspaceLayout) -> bool:
    if path == GUIDE_PATH:
        return True
    if not any(path.startswith(f"/{folder}/") for folder in layout.directories):
        return False
    parts = PurePosixPath(path).parts
    return (
        str(PurePosixPath(path)) == path
        and "\\" not in path
        and len(path) < 900
        and all(
            not part.startswith(".") or (index == 2 and parts[1:3] == ("firecrawl", ".artifacts"))
            for index, part in enumerate(parts)
        )
        and all(ord(char) >= 32 for char in path)
    )


async def _record(
    sink: RecordSink, store: BlobStore, path: str, data: bytes, media: str, status: str
) -> dict[str, JsonValue]:
    tenant = TenantId(sink.batch.unit.tenant)
    digest = await store.put(tenant, data, media)
    facts: dict[str, JsonValue] = {
        "path": path,
        "size": len(data),
        "hash": digest,
        "status": status,
    }
    await sink.open_and_close(
        "artifact",
        (hash_bytes(path.encode()),),
        facts=facts,
        body=StoredBody(digest, len(data), media),
        trust="outside",
    )
    return facts


async def _save(
    sink: RecordSink, store: BlobStore, part: CollectedOutput
) -> dict[str, JsonValue] | None:
    try:
        data = await store.get(TenantId(sink.batch.unit.tenant), part.hash)
    except BlobLost:
        return None
    if len(data) != part.size or hash_bytes(data) != part.hash:
        return None
    media = "application/octet-stream"
    status = "saved"
    try:
        text = data.decode()
    except UnicodeDecodeError:
        # Match the existing binary output policy. Never publish a literal session key.
        if any(value.encode() in data for value in sink.patterns.exact):
            return None
    else:
        media = "text/plain"
        data = redact(text, sink.patterns).encode()
        if data != text.encode():
            status = "redacted"
    return await _record(sink, store, "/workspace" + part.path, data, media, status)


async def capture_workspace(
    sink: RecordSink,
    store: BlobStore,
    layout: WorkspaceLayout,
    files: Sequence[CollectedOutput] | None,
) -> None:
    """Write an artifact per approved file and a deterministic index, even on partial capture."""
    if not layout.capture:
        return
    members: list[JsonValue] = []
    remaining = MAX_TOTAL_BYTES
    omitted = 0
    guide_found = False
    for part in sorted(files or (), key=lambda item: item.path):
        if not _visible(part.path, layout):
            continue
        if (
            len(members) >= MAX_FILES
            or part.size > min(remaining, MAX_FILE_BYTES)
            or redact(part.path, sink.patterns) != part.path
        ):
            omitted += 1
            continue
        saved = await _save(sink, store, part)
        if saved is None:
            omitted += 1
            continue
        if part.path == GUIDE_PATH and part.hash == layout.digest:
            guide_found = True
        remaining -= part.size
        members.append(saved)
    status = (
        "unavailable" if files is None else "partial" if omitted or not guide_found else "complete"
    )
    data = write_canonical(
        {
            "status": status,
            "guide": layout.digest,
            "directories": list(layout.directories),
            "files": members,
            "omitted": omitted,
        }
    )
    await _record(sink, store, INDEX, data, "application/json", status)
    await sink.flush()
