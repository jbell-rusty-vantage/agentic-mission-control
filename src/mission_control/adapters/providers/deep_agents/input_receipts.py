"""Verify deliveries against the receiving graph's actual first-turn state."""

from __future__ import annotations

import base64
import json
from collections.abc import Mapping, Sequence
from typing import Any

from langchain_core.messages import HumanMessage
from langchain_core.tools import StructuredTool, ToolException

from mission_control.adapters.providers.deep_agents.delivery import opening, read_input, recipient
from mission_control.adapters.providers.deep_agents.run_context import CURRENT_RUN, RunContext
from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.domain.engine.canonical_json import hash_bytes, write_canonical
from mission_control.domain.record.entry_types import StoredBody
from mission_control.domain.surface.edge_types import TenantId


def restore_receipt(document: dict[str, Any], generation: str) -> bytes:
    return write_canonical(
        {
            "kind": "workspace_restored",
            "source": document["restore"],
            "recipient": document["recipient"],
            "plan": document["plan"],
            "workspace_generation": generation,
        }
    )


async def attest_restore(run: RunContext, generation: str) -> None:
    document = await granted_delivery(run)
    if "restore" not in document:
        return
    data = restore_receipt(document, generation)
    digest = await run.custody.put(TenantId(run.spec.unit.tenant), data, "application/json")
    await run.ctx.record.open_and_close(
        "plan_delivered",
        (run.spec.unit.attempt, run.spec.session, digest),
        facts={"items": 0},
        body=StoredBody(digest, len(data), "application/json"),
    )
    await run.ctx.record.flush()


async def granted_delivery(run: RunContext) -> dict[str, Any]:
    if run.ctx.delivery is None:
        raise ProviderRefused("CONFIGURATION_CHANGED", "delivery")
    raw = await read_input(run.custody, run.spec.unit.tenant, run.ctx.delivery)
    doc: dict[str, Any] = json.loads(raw)
    if (
        doc.get("recipient") != recipient(run.spec.ref)
        or doc.get("plan") != run.spec.composition_hash
    ):
        raise ProviderRefused("CONFIGURATION_CHANGED", "delivery_recipient")
    return doc


async def verify_placement(run: RunContext, state: Mapping[str, Any]) -> None:
    if run.delivery_checked or not getattr(run.spec.native, "mc_verified_delivery", False):
        return
    doc = await granted_delivery(run)
    messages = state.get("messages", ())
    opener = next(
        (
            msg
            for msg in reversed(messages)
            if isinstance(msg, HumanMessage)
            and msg.id
            and msg.id.startswith("mc:opening:")
            and "mc_workspace_generation" in msg.additional_kwargs
        ),
        None,
    )
    if opener is None:
        raise ProviderRefused("CONFIGURATION_CHANGED", "workspace_generation")
    text, files = await opening(run.custody, run.spec.ref, run.ctx.delivery)
    if "restore" in doc:
        digest = hash_bytes(
            restore_receipt(doc, opener.additional_kwargs["mc_workspace_generation"])
        )
        rows = await run.ctx.entries(
            "plan_delivered", [(run.spec.unit.attempt, run.spec.session, digest)]
        )
        if not any(
            row.state == "closed" and row.body and row.body.hash == digest for row in rows.values()
        ):
            raise ProviderRefused("CONFIGURATION_CHANGED", "missing_restore_receipt")
    actual = state.get("files", {})
    backend = getattr(run.spec.native, "__dict__", {}).get("mc_backend")
    if backend is not None and files:
        from .session_files import file_data

        # 10, 7.10: on a sandbox the delivered files are verified where they were placed.
        got = await backend.adownload_files(list(files))
        actual = {f.path: file_data(f.content) for f in got if f.content is not None}
    if opener.content != text:
        raise ProviderRefused("CONFIGURATION_CHANGED", "inline_delivery")
    for path, expected in files.items():
        installed = actual.get(path)
        if not isinstance(installed, Mapping) or any(
            installed.get(k) != v for k, v in expected.items()
        ):
            raise ProviderRefused("INPUT_LOST", "file_delivery")
    # All present items passed before any receipt or first call. Empty plans attest their workspace.
    present = [item for item in doc["items"] if item["placement"] != "absent"]
    for item in present or [None]:
        receipt = write_canonical(
            {
                "recipient": doc["recipient"],
                "plan": doc["plan"],
                "workspace_generation": opener.additional_kwargs["mc_workspace_generation"],
                "item": item,
            }
        )
        digest = await run.custody.put(TenantId(run.spec.unit.tenant), receipt, "application/json")
        await run.ctx.record.open_and_close(
            "plan_delivered",
            (run.spec.unit.attempt, run.spec.session, digest),
            facts={"items": int(item is not None)},
            body=StoredBody(digest, len(receipt), "application/json"),
        )
    await run.ctx.record.flush()
    run.workspace_generation = str(opener.additional_kwargs["mc_workspace_generation"])
    run.delivery_checked = True


async def record_open(
    run: RunContext,
    name: str,
    path: object,
    call_id: str,
    files: Mapping[str, Any],
    messages: Sequence[Any] = (),
) -> None:
    if not isinstance(path, str) or run.workspace_generation is None:
        return
    doc: dict[str, Any] = (
        {"plan": run.spec.configuration_hash, "items": []}
        if "/sub:" in run.spec.unit.address
        else await granted_delivery(run)
    )
    placement = "file" if name == "read_file" else "reference"
    items = list(doc["items"])
    for message in messages:
        if (
            isinstance(message, HumanMessage)
            and message.id
            and message.id.startswith("mc:command:")
        ):
            for granted_path, ref in message.additional_kwargs.get("mc_files", {}).items():
                items.append(
                    {**ref, "placement": "file", "path": granted_path, "revision_id": None}
                )
    for item in items:
        if item["placement"] != placement or path != item["path"]:
            continue
        if placement == "file":
            installed = files.get(path)
            if not isinstance(installed, Mapping):
                return
            content = installed["content"]
            raw = (
                base64.b64decode(content)
                if installed.get("encoding") == "base64"
                else content.encode()
            )
            if hash_bytes(raw) != item["hash"]:
                return
        await run.ctx.record.open_and_close(
            "input_opened",
            (call_id,),
            facts={
                "binding": item["binding"],
                "placement": placement,
                "path": path,
                "hash": item["hash"],
                "revision_id": item["revision_id"],
                "plan_hash": doc["plan"],
                "call_id": call_id,
                "workspace_generation": run.workspace_generation,
            },
        )
        return


async def read_reference(reference: str, offset: int = 0, limit: int = 8192) -> str:
    """Open a bounded page of an opaque reference granted to this session."""
    if offset < 0 or not 1 <= limit <= 8192:
        raise ToolException("Use a nonnegative byte offset and a limit from 1 to 8192.")
    run = CURRENT_RUN.get()
    doc = await granted_delivery(run)
    item = next(
        (
            item
            for item in doc["items"]
            if item["placement"] == "reference" and item["path"] == reference
        ),
        None,
    )
    if item is None:
        raise ToolException("This session has no grant for that reference.")
    data = await read_input(run.custody, run.spec.unit.tenant, item["hash"])
    page = data[offset : offset + limit]
    try:
        value, encoding = page.decode(), "utf-8"
    except UnicodeDecodeError:
        value, encoding = base64.b64encode(page).decode("ascii"), "base64"
    return json.dumps(
        {
            "content": value,
            "encoding": encoding,
            "offset": offset,
            "size": len(data),
            "returned": len(page),
            "hash": hash_bytes(data),
        }
    )


def reference_tool() -> StructuredTool:
    return StructuredTool.from_function(
        coroutine=read_reference, name="open_reference", handle_tool_error=True
    )
