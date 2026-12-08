"""Confirm a byte replacement already approved by the named reviewer of a live packet."""

import base64
import binascii
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from uuid import UUID

from mission_control.application.engine.session_collaborators import EntrySubmitDesk
from mission_control.application.ports.blob_custody_port import BlobBytes, BlobScope, BlobTooLarge
from mission_control.application.ports.session_recorder_port import SessionRecorderPort
from mission_control.domain.agents.agent_configuration import (
    ConfigInvalid,
    parse_worker_configuration,
)
from mission_control.domain.engine.canonical_json import hash_bytes, hash_canonical
from mission_control.domain.json_value import JsonValue
from mission_control.domain.surface.edge_types import CallContext, Handler, OperationEntry


@dataclass(frozen=True)
class EditRequest:
    request_ref: UUID
    displayed_revision: UUID
    data_base64: str


@dataclass(frozen=True)
class EditReply:
    receipt: Mapping[str, JsonValue]


async def check_edit_bytes(
    custody: BlobBytes,
    call: CallContext,
    grant: Mapping[str, JsonValue],
    request_ref: UUID,
    data: bytes,
) -> EditReply | None:
    digest = hash_bytes(data)
    config_hash = str(grant["configuration_hash"])
    raw = await custody.get(call.tenant, config_hash)
    if hash_bytes(raw) != config_hash:
        return EditReply({"state": "invalid", "field": "configuration"})
    try:
        cfg = parse_worker_configuration(raw)
    except ConfigInvalid:
        return EditReply({"state": "invalid", "field": "configuration"})
    output = str(grant["output"])
    contract = next((row for row in cfg.outputs if row.name == output and not row.standard), None)
    if (
        contract is None
        or hash_canonical(contract) != grant["contract_hash"]
        or contract.form not in ("file", "text")
        or contract.facts
        or getattr(contract, "requires", ())
        or getattr(contract, "checks", ())
        or getattr(contract, "candidate_registration", None)
    ):
        return EditReply({"state": "rejudge_required", "field": "contract"})
    result = await EntrySubmitDesk(cfg, set()).submit(
        str(request_ref), output, digest, len(data), {}, data
    )
    if result.outcome != "recorded":
        return EditReply(
            {"state": "invalid", "field": "value", "rules": [r.reason for r in result.refusals]}
        )
    try:
        actual = await custody.put(call.tenant, data, str(grant["media_type"]))
    except BlobTooLarge:
        return EditReply({"state": "invalid", "field": "size"})
    if actual != digest:
        return EditReply({"state": "invalid", "field": "hash"})
    return None


class OutputEdits:
    def __init__(
        self,
        rows: SessionRecorderPort,
        custody: BlobBytes,
        wake: Callable[[str, UUID, str], Awaitable[None]],
    ) -> None:
        self.wake = wake
        self.rows = rows
        self.custody = custody

    async def reply(self, call: CallContext, result: Mapping[str, JsonValue]) -> EditReply:
        receipt = dict(result)
        scope = receipt.pop("wake_scope", None)
        run_id = receipt.get("run_id")
        if receipt.get("state") == "edited" and isinstance(scope, str) and isinstance(run_id, str):
            await self.wake(call.application, UUID(run_id), scope)
        return EditReply(receipt)

    async def confirm(self, call: CallContext, request: EditRequest) -> EditReply:
        actor = call.actor_chain[-1]
        if len(call.actor_chain) != 1 or actor.kind != "person" or actor.principal != call.subject:
            return EditReply({"state": "unavailable"})
        try:
            data = base64.b64decode(request.data_base64, validate=True)
        except (binascii.Error, ValueError):
            return EditReply({"state": "invalid", "field": "data_base64"})
        scope = BlobScope(call.tenant, call.application)
        digest = hash_bytes(data)
        keys = (request.request_ref, actor.principal, request.displayed_revision, digest)
        grant = await self.rows.inspect_output_edit(scope, *keys)
        if grant.get("state") != "approved":
            return await self.reply(call, grant)
        invalid = await check_edit_bytes(self.custody, call, grant, request.request_ref, data)
        if invalid is not None:
            return invalid
        return await self.reply(
            call,
            await self.rows.confirm_output_edit(
                scope, *keys, len(data), str(grant["contract_hash"])
            ),
        )


def edit_operation(handler: Handler) -> OperationEntry:
    return OperationEntry(
        "edit_output",
        "act",
        frozenset({"person"}),
        True,
        ("mc.human-review",),
        "Output ledger",
        EditRequest,
        EditReply,
        "Confirm the reviewed replacement of one exact file or text output.",
        None,
        frozenset({"api"}),
        None,
        handler,
    )
