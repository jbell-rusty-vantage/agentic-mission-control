"""Confirm a byte replacement already approved by the named reviewer of a live packet."""

import base64
import binascii
import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from uuid import UUID

from mission_control.application.engine.compute_activity import read_compute_contracts
from mission_control.application.engine.session_collaborators import EntrySubmitDesk
from mission_control.application.ports.blob_custody_port import BlobBytes, BlobScope, BlobTooLarge
from mission_control.application.ports.session_recorder_port import SessionRecorderPort
from mission_control.domain.agents.agent_configuration import (
    ConfigInvalid,
    ConfigOutput,
    HistoricalOutput,
    parse_worker_configuration,
)
from mission_control.domain.engine.canonical_json import hash_bytes, hash_canonical
from mission_control.domain.engine.operator_contracts import OperatorFailure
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


@dataclass(frozen=True)
class EditedOutput:
    outputs: tuple[ConfigOutput | HistoricalOutput, ...]


def edited_contract(
    raw: bytes, output: str, contract_hash: object
) -> ConfigOutput | HistoricalOutput | EditReply:
    """The sealed contract a person's edit is checked against, or the refusal (13 §8, 14 §5.2).

    The producer's sealed configuration is an agent's worker configuration or, for a container's
    projected output such as a loop's export, a compute configuration. Rejudgement is the
    checkpoint's sealed `rejudge_edit` policy, which the round's packet carries and the SQL desk
    applies; a profile's `requires`, checks or candidate registration do not by themselves call for
    a judge. The deterministic part of the contract still runs on the edited bytes. A declared fact
    would go stale under an edit, so an output that declares facts keeps its judge.
    """
    outputs: tuple[ConfigOutput | HistoricalOutput, ...]
    try:
        outputs = tuple(parse_worker_configuration(raw).outputs)
    except ConfigInvalid:
        try:
            outputs = read_compute_contracts(json.loads(raw)["outputs"]).outputs
        except (ValueError, KeyError, TypeError, OperatorFailure):
            return EditReply({"state": "invalid", "field": "configuration"})
    contract = next((row for row in outputs if row.name == output and not row.standard), None)
    if contract is None or hash_canonical(contract) != contract_hash:
        return EditReply({"state": "rejudge_required", "field": "contract"})
    if contract.form not in ("file", "text") or contract.facts:
        return EditReply({"state": "rejudge_required", "field": "contract"})
    return contract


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
    contract = edited_contract(raw, str(grant["output"]), grant["contract_hash"])
    if isinstance(contract, EditReply):
        return contract
    # The edit keeps its parent's stated claims (facets and cited assertions), never a verdict.
    stated = grant.get("stated")
    claims = (
        {k: v for k, v in stated.items() if k != "assessment"}
        if isinstance(stated, Mapping)
        else {}
    )
    result = await EntrySubmitDesk(EditedOutput((contract,)), set()).submit(
        str(request_ref), contract.name, digest, len(data), claims, data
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
