"""Verify deliveries against the receiving graph's actual first-turn state."""

from __future__ import annotations

import base64
import json
from collections.abc import Mapping, Sequence
from typing import Any

from langchain_core.messages import HumanMessage, ToolMessage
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
    # An inline copy never fulfills an explicit request to open the installed file.
    run.required_opens = tuple(
        {**item, "placement": "file"} if item["placement"] == "both" else item
        for item in present
        if item.get("needs", {}).get("opened") is True
    )
    if any(item["placement"] not in {"file", "reference"} for item in run.required_opens):
        raise ProviderRefused("CONFIGURATION_CHANGED", "opening_placement")
    if any(
        item.get("needs", {}).get("all_pages")
        and (item["placement"] != "reference" or not item["needs"].get("opened"))
        for item in present
    ):
        raise ProviderRefused("CONFIGURATION_CHANGED", "opening_pages")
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


async def missing_open(run: RunContext, messages: Sequence[Any]) -> str | None:
    """Require a successful earlier tool turn and the recipient's durable record for each open."""
    if not run.required_opens:
        return None
    calls = {
        (m.tool_call_id, m.name)
        for m in messages
        if isinstance(m, ToolMessage)
        and m.status != "error"
        and m.name in {"read_file", "open_reference"}
    }
    # After compaction an agent can reopen a missing member. Never infer a read from the
    # presence of the path, a search, a concurrent tool call, or another session's history.
    opened: dict[str, list[object]] = {}
    keys = [(key,) for key in sorted({key for key, _ in calls})]
    for i in range(0, len(keys), 64):
        rows = await run.ctx.entries("input_opened", keys[i : i + 64])
        for row in rows.values():
            facts = row.facts
            tool = "read_file" if facts.get("placement") == "file" else "open_reference"
            if (
                row.kind == "input_opened"
                and row.state == "closed"
                and (facts.get("call_id"), tool) in calls
                and facts.get("workspace_generation") == run.workspace_generation
                and facts.get("plan_hash") == run.spec.composition_hash
            ):
                identity = hash_bytes(write_canonical(_identity(facts)))
                opened.setdefault(identity, []).append(facts.get("page"))
    for item in run.required_opens:
        pages = opened.get(hash_bytes(write_canonical(_identity(item))), [])
        if item.get("needs", {}).get("all_pages"):
            offset = first_gap(pages, item["size"])
            if offset is not None:
                return (
                    f"Input {item['binding']} needs all pages. Call open_reference("
                    f"reference={json.dumps(item['path'])}, offset={offset}). "
                    "Follow next_offset until null. Then submit in a later turn."
                )
        elif not pages:
            path = json.dumps(item["path"])
            tool = (
                f"read_file(file_path={path})"
                if item["placement"] == "file"
                else (f"open_reference(reference={path})")
            )
            return (
                f"Before submitting, open input {item['binding']} with {tool}. "
                "Read the result, then submit in a later turn."
            )
    return None


def _identity(item: Mapping[str, Any]) -> list[Any]:
    return [item.get(key) for key in ("binding", "path", "placement", "hash", "revision_id")]


def first_gap(pages: Sequence[object], size: int) -> int | None:
    """Return the first uncovered byte, never adding duplicate or overlapping ranges."""
    ranges = []
    for page in pages:
        if not isinstance(page, Mapping) or page.get("size") != size:
            continue
        offset, count = page.get("offset"), page.get("returned")
        if type(offset) is not int or type(count) is not int:
            continue
        if 0 <= offset <= size and 0 <= count <= min(8192, size - offset):
            ranges.append((offset, offset + count))
    end = 0
    for start, stop in sorted(ranges):
        if start > end:
            break
        end = max(end, stop)
    return None if ranges and end == size else end


def observed_page(result: object, item: Mapping[str, Any]) -> dict[str, Any] | None:
    """Describe only bytes actually returned by the trusted reference tool."""
    if not isinstance(result, str):
        return None
    try:
        body = json.loads(result)
        if (
            type(body["size"]) is not int
            or body["hash"] != item["hash"]
            or body["size"] != item["size"]
        ):
            return None
        start, count = body["offset"], body["returned"]
        if type(start) is not int or type(count) is not int or start < 0:
            return None
        if not 0 <= count <= 8192 or start + count > item["size"] or (not count and item["size"]):
            return None
        if not isinstance(body["content"], str) or body["encoding"] not in ("utf-8", "base64"):
            return None
        raw = (
            body["content"].encode()
            if body["encoding"] == "utf-8"
            else base64.b64decode(body["content"], validate=True)
        )
        if len(raw) != count:
            return None
        end = start + count
        if end == item["size"]:
            if body["next_offset"] is not None or (not start and hash_bytes(raw) != item["hash"]):
                return None
        elif type(body["next_offset"]) is not int or body["next_offset"] != end:
            return None
        return {"offset": start, "returned": count, "size": item["size"], "hash": hash_bytes(raw)}
    except (KeyError, TypeError, ValueError):
        return None


async def record_open(
    run: RunContext,
    name: str,
    path: object,
    call_id: str,
    files: Mapping[str, Any],
    messages: Sequence[Any] = (),
    *,
    result_content: object = None,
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
        expected = "file" if item["placement"] == "both" else item["placement"]
        if expected != placement or path != item["path"]:
            continue
        page = None
        if placement == "reference":
            page = observed_page(result_content, item)
            if page is None:
                return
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
                **({"page": page} if page is not None else {}),
            },
        )
        return


async def read_reference(reference: str, offset: int = 0, limit: int = 8192) -> str:
    """Read a granted reference directly by its exact handle. Follow next_offset until null."""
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
    return reference_page(data, offset, limit)


def reference_page(data: bytes, offset: int, limit: int) -> str:
    if offset and offset >= len(data):
        raise ToolException("This offset is outside the reference. Start at offset 0.")
    page = data[offset : offset + limit]
    try:
        value, encoding = page.decode(), "utf-8"
    except UnicodeDecodeError as error:
        # Preserve a complete leading text segment at a page boundary. Tiny windows,
        # binary data and offsets inside a code point remain byte-exact via base64.
        if error.start and error.reason == "unexpected end of data" and offset + limit < len(data):
            page = page[: error.start]
            value, encoding = page.decode(), "utf-8"
        else:
            value, encoding = base64.b64encode(page).decode("ascii"), "base64"
    end = offset + len(page)
    return json.dumps(
        {
            "content": value,
            "encoding": encoding,
            "offset": offset,
            "size": len(data),
            "returned": len(page),
            "next_offset": end if end < len(data) else None,
            "hash": hash_bytes(data),
        }
    )


def reference_tool(*, guided: bool = False) -> StructuredTool:
    guide = (
        "Read a granted input with its exact handle, starting at byte offset 0. "
        "Keep the handle and pass each next_offset until null. Decode each page by its "
        "encoding, then join the bytes before resolving JSON pointers and evidence IDs. "
        "An ID or JSON pointer is never a handle."
    )
    return StructuredTool.from_function(
        coroutine=read_reference,
        name="open_reference",
        description=guide if guided else None,
        handle_tool_error=True,
    )
