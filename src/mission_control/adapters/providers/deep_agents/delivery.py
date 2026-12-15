"""Resolve sealed plan references and build the session's first user message."""

import base64
import json
from pathlib import PurePosixPath
from typing import Any
from uuid import UUID

from jsonpointer import JsonPointerException, resolve_pointer

from mission_control.adapters.providers.deep_agents.input_media import (
    Content,
    media_block,
    validate_inline,
)
from mission_control.adapters.providers.deep_agents.input_sections import (
    describe_sections,
    section_guide,
)
from mission_control.adapters.providers.deep_agents.registration import verify_registration
from mission_control.application.ports.blob_custody_port import BlobBytes, BlobLost
from mission_control.application.ports.provider_port import (
    Delivery,
    ProviderRefused,
    SessionRef,
    SessionSpec,
)
from mission_control.domain.agents.candidate_contract import RegistrationRoute
from mission_control.domain.engine.canonical_json import (
    Hash,
    encode_value,
    hash_bytes,
    hash_canonical,
    write_canonical,
)
from mission_control.domain.engine.compiler.media_blocks import MAX_MEDIA_BYTES
from mission_control.domain.engine.sealed_plan import SealedPlan
from mission_control.domain.surface.edge_types import TenantId


async def read_input(custody: BlobBytes, tenant: UUID, digest: str) -> bytes:
    try:
        raw = await custody.get(TenantId(tenant), digest)
    except BlobLost as exc:
        raise ProviderRefused("INPUT_LOST") from exc
    if hash_bytes(raw) != digest:
        raise ProviderRefused("INPUT_LOST", "digest")
    return raw


def recipient(session: SessionRef) -> dict[str, object]:
    unit = session.unit
    return {
        "tenant": str(unit.tenant),
        "application": unit.application,
        "run": str(unit.run_id),
        "address": unit.address,
        "attempt": unit.attempt,
        "session": session.session,
        "thread": session.handle.get("thread_id"),
    }


def workspace_path(path: str) -> bool:
    parts = PurePosixPath(path).parts
    return (
        len(parts) >= 2
        and parts[0] == "/"
        and str(PurePosixPath(path)) == path
        and "\\" not in path
        and all(
            not part.startswith(".") or (index == 2 and parts[1:3] == ("firecrawl", ".artifacts"))
            for index, part in enumerate(parts)
        )
        and parts[1] not in {"skills", "inputs", "memories", "AGENTS.md"}
    )


async def restored_files(
    custody: BlobBytes, session: SessionRef, restore: dict[str, Any]
) -> dict[str, dict[str, str]]:
    snapshot = json.loads(await read_input(custody, session.unit.tenant, restore["hash"]))
    source = snapshot["source"]
    expected = {
        **recipient(session),
        **{key: restore[key] for key in ("address", "attempt", "session")},
    }
    if not snapshot.get("generation") or any(
        source.get(key) != expected[key] for key in expected if key != "thread"
    ):
        raise ProviderRefused("CONFIGURATION_CHANGED", "workspace_source")
    files = {}
    for item in snapshot["files"]:
        path = item["path"]
        if not workspace_path(path) or path in files:
            raise ProviderRefused("CONFIGURATION_CHANGED", "workspace_path")
        raw = await read_input(custody, session.unit.tenant, item["hash"])
        if len(raw) != item["size"]:
            raise ProviderRefused("INPUT_LOST", "workspace_file")
        try:
            files[path] = {"encoding": "utf-8", "content": raw.decode()}
        except UnicodeDecodeError:
            files[path] = {"encoding": "base64", "content": base64.b64encode(raw).decode()}
    return files


async def deliver(
    custody: BlobBytes,
    spec: SessionSpec,
    plan: SealedPlan,
    registration: RegistrationRoute | None = None,
) -> Delivery:
    if plan.verified_delivery and (
        plan.address != spec.unit.address
        or plan.attempt != spec.unit.attempt
        or plan.hash != spec.composition_hash
    ):
        raise ProviderRefused("CONFIGURATION_CHANGED", "plan")
    items: list[dict[str, Any]] = []
    witnesses = {
        entry.needs.registered_by
        for entry in plan.entries
        if entry.needs and entry.needs.registered_by
    }
    receipts: dict[str, bytes] = {}
    remaining = MAX_MEDIA_BYTES
    for entry in plan.entries:
        sections = entry.needs.sections if entry.needs else ()
        if sections and (len(entry.sources) != 1 or not plan.verified_delivery):
            raise ProviderRefused("INPUT_SECTION_INVALID", "source")
        for src in entry.sources:
            index = None
            block = None
            digest, size, media = src.hash, src.size, src.media_type
            placement = "absent" if not digest else src.placement or "file"
            source = str(src.unit) if src.unit else "inputs"
            path = None
            if digest:
                raw = await read_input(custody, spec.unit.tenant, digest)
                if len(raw) != size:
                    raise ProviderRefused("INPUT_LOST", "size")
                if entry.binding in witnesses:
                    receipts[entry.binding] = raw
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
                if placement in {"inline", "both"}:
                    config = getattr(spec.native, "mc_config", None)
                    model = config.model.body if config else {}
                    block = validate_inline(raw, media, model, remaining)
                    if block != "text":
                        remaining -= len(raw)
                if placement in {"file", "both"}:
                    directory = f"/{source.rsplit('/', 1)[-1]}" if entry.form == "collect" else ""
                    path = f"/inputs/{entry.binding}{directory}/{src.output}"
                elif placement == "reference":
                    path = hash_canonical(
                        {"plan": plan.hash, "recipient": recipient(spec.ref), "index": len(items)}
                    )
                elif placement not in {"absent", "inline"}:
                    raise ValueError("unknown input placement")
            if sections:
                if placement not in {"file", "both", "reference"} or not digest:
                    raise ProviderRefused("INPUT_SECTION_INVALID", "source")
                index = describe_sections(raw, sections)
            items.append(
                {
                    "binding": entry.binding,
                    **({"sections": index} if index else {}),
                    "source": source,
                    "output": src.output,
                    "select": entry.select,
                    "hash": digest,
                    "size": size,
                    "media_type": media,
                    "source_hash": src.hash if entry.select is not None else None,
                    "source_size": src.size if entry.select is not None else None,
                    "placement": placement,
                    **({"block": block} if block and block != "text" else {}),
                    "path": path,
                    **({"needs": encode_value(entry.needs)} if entry.needs else {}),
                    **({"contract": encode_value(src.contract)} if src.contract else {}),
                    **(
                        {
                            "form": entry.form,
                            "revision_id": src.revision_id,
                            "revision": src.revision,
                            "source_attempt": src.source_attempt,
                            "status": src.status,
                        }
                        if plan.verified_delivery
                        else {}
                    ),
                }
            )
    if witnesses:
        verify_registration(plan, receipts, spec.unit, registration)
    document: dict[str, Any] = {"items": items}
    if plan.verified_delivery:
        document.update({"plan": plan.hash, "recipient": recipient(spec.ref)})
    if plan.context_version:
        document["context_version"] = plan.context_version
    if plan.workspace_source:
        origin = plan.workspace_source
        document["restore"] = {
            "address": origin.address,
            "attempt": origin.attempt,
            "session": origin.session,
            "hash": origin.digest,
        }
    data = write_canonical(document)
    digest = await custody.put(TenantId(spec.unit.tenant), data, "application/json")
    return Delivery(digest, len(data), len(items), ())


async def opening(
    custody: BlobBytes, session: SessionRef, document: Hash | None
) -> tuple[Content, dict[str, dict[str, str]]]:
    payload = (
        json.loads(await read_input(custody, session.unit.tenant, document)) if document else {}
    )
    if "recipient" in payload and payload["recipient"] != recipient(session):
        raise ProviderRefused("CONFIGURATION_CHANGED", "delivery_recipient")
    items = payload.get("items", [])
    lines = []
    blocks: list[str | dict[str, Any]] = []
    files = (
        await restored_files(custody, session, payload["restore"]) if payload.get("restore") else {}
    )
    for item in items:
        binding = item["binding"]
        missing_selection = item["placement"] == "absent" and item.get("source_hash")
        if item.get("form") == "collect":
            status = (
                "absent" if missing_selection and payload.get("context_version") else item["status"]
            )
            lines.append(
                f"Member {binding}: {item['source']}.{item['output']} ({status or 'present'})"
            )
        elif missing_selection and payload.get("context_version"):
            lines.append(f"Input {binding} is absent at the selected pointer.")
        if item["placement"] == "absent":
            continue
        if item.get("sections"):
            lines.append(section_guide(binding, item["sections"]))
        if item["placement"] == "reference":
            if item.get("needs", {}).get("opened"):
                handle = json.dumps(item["path"])
                lines.append(
                    f"Reference {binding} ({item['size']} bytes). Before submission call "
                    f"open_reference(reference={handle}, offset=0). "
                    "This handle is only available through open_reference. "
                    "Follow next_offset until null."
                )
            else:
                lines.append(f"Reference {binding}: {item['path']} (open_reference)")
            continue
        data = await read_input(custody, session.unit.tenant, item["hash"])
        if item["placement"] in {"inline", "both"}:
            if item.get("block"):
                lines.append(f"Input {binding} ({item['media_type']}):")
                blocks.append({"type": "text", "text": "\n\n".join(lines)})
                lines.clear()
                blocks.append(media_block(item, data))
            else:
                lines.append(f"Input {binding}:\n{data.decode()}")
        if item["placement"] in {"file", "both"}:
            path = item["path"]
            if path in files:
                raise ProviderRefused("CONFIGURATION_CHANGED", "input_path")
            line = f"File {binding}: {path}"
            if item.get("needs", {}).get("opened"):
                line += f" (call read_file(file_path={json.dumps(path)}) before submission)"
            lines.append(line)
            try:
                content = {"content": data.decode(), "encoding": "utf-8"}
            except UnicodeDecodeError:
                content = {"content": base64.b64encode(data).decode(), "encoding": "base64"}
            files[path] = content
    if blocks:
        if lines:
            blocks.append({"type": "text", "text": "\n\n".join(lines)})
        return blocks, files
    return "\n\n".join(lines) or "No inputs.", files
