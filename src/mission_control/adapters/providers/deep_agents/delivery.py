"""Resolve sealed plan references and build the session's first user message."""

import base64
import json
from uuid import UUID

from jsonpointer import JsonPointerException, resolve_pointer

from mission_control.application.ports.blob_custody_port import BlobBytes, BlobLost
from mission_control.application.ports.provider_port import (
    Delivery,
    ProviderRefused,
    SessionRef,
    SessionSpec,
)
from mission_control.domain.engine.canonical_json import Hash, write_canonical
from mission_control.domain.engine.sealed_plan import SealedPlan
from mission_control.domain.surface.edge_types import TenantId


async def read_input(custody: BlobBytes, tenant: UUID, digest: str) -> bytes:
    try:
        return await custody.get(TenantId(tenant), digest)
    except BlobLost as exc:
        raise ProviderRefused("INPUT_LOST") from exc


async def deliver(custody: BlobBytes, spec: SessionSpec, plan: SealedPlan) -> Delivery:
    items = []
    for entry in plan.entries:
        for src in entry.sources:
            digest, size, media = src.hash, src.size, src.media_type
            placement = "absent" if not digest else src.placement or "file"
            source = str(src.unit) if src.unit else "inputs"
            path = None
            if digest:
                raw = await read_input(custody, spec.unit.tenant, digest)
                if entry.select is not None:
                    try:
                        raw = write_canonical(resolve_pointer(json.loads(raw), str(entry.select)))
                    except JsonPointerException:
                        digest = size = media = None
                        placement = "absent"
                    else:
                        media = "application/json"
                        size = len(raw)
                        digest = await custody.put(TenantId(spec.unit.tenant), raw, media)
                if placement == "file":
                    directory = f"/{source.rsplit('/', 1)[-1]}" if entry.form == "collect" else ""
                    path = f"/inputs/{entry.binding}{directory}/{src.output}"
                elif placement not in {"absent", "inline"}:
                    raise ValueError("unknown input placement")
            items.append(
                {
                    "binding": entry.binding,
                    "source": source,
                    "output": src.output,
                    "select": entry.select,
                    "hash": digest,
                    "size": size,
                    "media_type": media,
                    "source_hash": src.hash if entry.select is not None else None,
                    "source_size": src.size if entry.select is not None else None,
                    "placement": placement,
                    "path": path,
                }
            )
    data = write_canonical({"items": items})
    digest = await custody.put(TenantId(spec.unit.tenant), data, "application/json")
    return Delivery(digest, len(data), len(items), ())


async def opening(
    custody: BlobBytes, session: SessionRef, document: Hash | None
) -> tuple[str, dict[str, dict[str, str]]]:
    items = (
        json.loads(await read_input(custody, session.unit.tenant, document))["items"]
        if document
        else []
    )
    lines, files = [], {}
    for item in items:
        binding = item["binding"]
        if item["placement"] == "absent":
            continue
        data = await read_input(custody, session.unit.tenant, item["hash"])
        if item["placement"] == "inline":
            lines.append(f"Input {binding}:\n{data.decode()}")
        else:
            path = item["path"]
            lines.append(f"File {binding}: {path}")
            try:
                content = {"content": data.decode(), "encoding": "utf-8"}
            except UnicodeDecodeError:
                content = {"content": base64.b64encode(data).decode(), "encoding": "base64"}
            files[path] = content
    return "\n\n".join(lines) or "No inputs.", files
