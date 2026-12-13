"""Confirm a byte replacement already approved by the named reviewer of a live packet."""

import base64
import binascii
import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from uuid import UUID

from mission_control.application.control.receipt_refusals import refusal_for
from mission_control.application.engine.compute_activity import read_compute_contracts
from mission_control.application.engine.session_collaborators import EntrySubmitDesk
from mission_control.application.ports.blob_custody_port import BlobBytes, BlobScope, BlobTooLarge
from mission_control.application.ports.session_recorder_port import SessionRecorderPort
from mission_control.application.refusals import RefusalFactory
from mission_control.domain.agents.agent_configuration import (
    ConfigInvalid,
    ConfigOutput,
    HistoricalOutput,
    parse_worker_configuration,
)
from mission_control.domain.engine.canonical_json import hash_bytes, hash_canonical
from mission_control.domain.engine.operator_contracts import OperatorFailure
from mission_control.domain.json_value import JsonValue
from mission_control.domain.surface.edge_types import CallContext, Refusal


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
    raw: bytes, output: str, contract_hash: object, refusals: RefusalFactory
) -> ConfigOutput | HistoricalOutput | Refusal:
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
            return refusals.make(
                "ACT_INVALID",
                reason="configuration",
                why="The producer's sealed configuration could not be read.",
            )
    contract = next((row for row in outputs if row.name == output and not row.standard), None)
    if contract is None or hash_canonical(contract) != contract_hash:
        return refusals.make(
            "REJUDGE_REQUIRED", reason="contract", why="The output's sealed contract changed."
        )
    if contract.form not in ("file", "text") or contract.facts:
        return refusals.make(
            "REJUDGE_REQUIRED",
            reason="contract",
            why="Only a file or text output that declares no facts is edited without a judge.",
        )
    return contract


async def check_edit_bytes(
    custody: BlobBytes,
    call: CallContext,
    grant: Mapping[str, JsonValue],
    request_ref: UUID,
    data: bytes,
    refusals: RefusalFactory,
) -> Refusal | None:
    """Check edited bytes against the output's sealed contract and keep them in custody.

    Returns:
        None when the bytes fit and are kept, else the refusal of what was found.
    """
    digest = hash_bytes(data)
    config_hash = str(grant["configuration_hash"])
    raw = await custody.get(call.tenant, config_hash)
    if hash_bytes(raw) != config_hash:
        return refusals.make(
            "ACT_INVALID",
            reason="configuration",
            why="The producer's sealed configuration is not the bytes of its hash.",
        )
    contract = edited_contract(raw, str(grant["output"]), grant["contract_hash"], refusals)
    if isinstance(contract, Refusal):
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
        rules = ", ".join(refusal.reason or refusal.code for refusal in result.refusals)
        return refusals.make(
            "ACT_INVALID",
            reason="value",
            why=f"The edited bytes break the output's rules: {rules}.",
        )
    try:
        actual = await custody.put(call.tenant, data, str(grant["media_type"]))
    except BlobTooLarge:
        return refusals.make(
            "ACT_INVALID", reason="size", why="The edited bytes are larger than custody keeps."
        )
    if actual != digest:
        return refusals.make(
            "ACT_INVALID", reason="hash", why="Custody kept the bytes under another hash."
        )
    return None


class OutputEdits:
    """Confirm the replacement of an output that its reviewer approved.

    Used by: ControlHandlers. Calls: SessionRecorderPort, BlobBytes, the scheduler's wake.
    """

    def __init__(
        self,
        rows: SessionRecorderPort,
        custody: BlobBytes,
        wake: Callable[[str, UUID, str], Awaitable[None]],
        refusals: RefusalFactory,
    ) -> None:
        self.wake = wake
        self.rows = rows
        self.custody = custody
        self.refusals = refusals

    async def reply(
        self, call: CallContext, result: Mapping[str, JsonValue]
    ) -> EditReply | Refusal:
        refused = refusal_for(result, self.refusals)
        if refused is not None:
            return refused
        receipt = dict(result)
        scope = receipt.pop("wake_scope", None)
        run_id = receipt.get("run_id")
        if receipt.get("state") == "edited" and isinstance(scope, str) and isinstance(run_id, str):
            await self.wake(call.application, UUID(run_id), scope)
        return EditReply(receipt)

    async def confirm(self, call: CallContext, request: EditRequest) -> EditReply | Refusal:
        actor = call.actor_chain[-1]  # the person themself: the edge checked `needs`
        try:
            data = base64.b64decode(request.data_base64, validate=True)
        except (binascii.Error, ValueError):
            return self.refusals.make(
                "ACT_INVALID", reason="data_base64", why="`data_base64` is not base64."
            )
        scope = BlobScope(call.tenant, call.application)
        digest = hash_bytes(data)
        keys = (request.request_ref, actor.principal, request.displayed_revision, digest)
        grant = await self.rows.inspect_output_edit(scope, *keys)
        if grant.get("state") != "approved":
            return await self.reply(call, grant)
        refused = await check_edit_bytes(
            self.custody, call, grant, request.request_ref, data, self.refusals
        )
        if refused is not None:
            return refused
        return await self.reply(
            call,
            await self.rows.confirm_output_edit(
                scope, *keys, len(data), str(grant["contract_hash"])
            ),
        )
