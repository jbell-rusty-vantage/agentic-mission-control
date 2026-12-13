"""Address next-turn messages and immutable custody files to a single live generation."""

import base64
import binascii
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Literal, Protocol
from uuid import UUID

from mission_control.application.control.receipt_refusals import STALE_COMMAND, refusal_for
from mission_control.application.ports.blob_custody_port import BlobBytes
from mission_control.application.refusals import RefusalFactory
from mission_control.domain.engine.canonical_json import hash_bytes, hash_canonical
from mission_control.domain.json_value import JsonValue
from mission_control.domain.surface.edge_types import CallContext, Refusal


@dataclass(frozen=True)
class CommandTarget:
    run_id: UUID
    address: str
    attempt: int
    generation: int


@dataclass(frozen=True)
class ContextFile:
    target: CommandTarget
    ref: str
    data_base64: str


@dataclass(frozen=True)
class Command:
    target: CommandTarget
    kind: Literal[
        "tell", "add_context", "interrupt", "relay", "pause", "resume", "stop", "raise_budget"
    ]
    payload: Mapping[str, JsonValue]


@dataclass(frozen=True)
class CommandReply:
    receipt: Mapping[str, JsonValue]


@dataclass(frozen=True)
class CommandLookup:
    run_id: UUID
    sender: UUID
    id: str


@dataclass(frozen=True)
class MoneyLookup:
    run_id: UUID
    after: int = 0
    through: int | None = None


@dataclass(frozen=True)
class MoneyPolicy:
    expected_version: int
    maximum_usd: str
    price_ref: str
    usd_per_token: str


class CommandRows(Protocol):
    async def read_command(
        self, call: CallContext, query: CommandLookup
    ) -> Mapping[str, JsonValue]: ...

    async def money_account(
        self, call: CallContext, query: MoneyLookup
    ) -> Mapping[str, JsonValue]: ...

    async def configure_policy(
        self, call: CallContext, policy: MoneyPolicy
    ) -> Mapping[str, JsonValue]: ...
    async def context_file(
        self, call: CallContext, target: CommandTarget, ref: str, digest: str, commit: bool
    ) -> Mapping[str, JsonValue]: ...
    async def accept_command(
        self, call: CallContext, command: Command, digest: str
    ) -> Mapping[str, JsonValue]: ...


def valid_target(target: CommandTarget) -> bool:
    return (
        0 < len(target.address) <= 900
        and 0 < target.attempt < 2**31
        and 0 < target.generation < 2**31
    )


def valid_budget_waiters(value: JsonValue) -> bool:
    if not isinstance(value, list) or len(value) > 64:
        return False
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, dict) or set(item) != {
            "task",
            "origin",
            "generation",
            "display_hash",
        }:
            return False
        task, origin = item["task"], item["origin"]
        generation, digest = item["generation"], item["display_hash"]
        if not isinstance(task, str) or not isinstance(origin, str) or task in seen:
            return False
        try:
            if str(UUID(task)) != task or str(UUID(origin)) != origin:
                return False
        except ValueError:
            return False
        if type(generation) is not int or not 0 < generation < 2**31:
            return False
        if not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            return False
        seen.add(task)
    return True


def valid_command(command: Command) -> bool:
    payload = command.payload
    if command.kind in ("pause", "stop", "relay"):
        return not payload
    if command.kind == "resume":
        ref = payload.get("pause_ref")
        return set(payload) == {"pause_ref"} and isinstance(ref, str) and 1 <= len(ref) <= 256
    if command.kind == "raise_budget":
        return (
            set(payload) == {"account", "metric", "new_ceiling", "expected_version", "waiters"}
            and command.target.address == ""
            and payload["account"] == str(command.target.run_id)
            and payload["metric"] == "USD"
            and isinstance(payload["new_ceiling"], str)
            and bool(re.fullmatch(r"(0|[1-9][0-9]{0,10})(\.[0-9]{1,6})?", payload["new_ceiling"]))
            and type(payload["expected_version"]) is int
            and 0 < payload["expected_version"] < 2**63
            and valid_budget_waiters(payload["waiters"])
        )
    if command.kind in ("tell", "interrupt"):
        text = payload.get("message")
        return (
            set(payload) == {"message"} and isinstance(text, str) and 0 < len(text.encode()) <= 8192
        )
    items = payload.get("attachments")
    if set(payload) != {"attachments"} or not isinstance(items, list) or not 1 <= len(items) <= 8:
        return False
    names = set()
    for item in items:
        if not isinstance(item, dict) or set(item) != {"ref", "hash", "purpose"}:
            return False
        ref, digest = item["ref"], item["hash"]
        if (
            not isinstance(ref, str)
            or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", ref)
            or ref in names
        ):
            return False
        if (
            not isinstance(digest, str)
            or not re.fullmatch(r"sha256:[a-f0-9]{64}", digest)
            or item["purpose"] != "source"
        ):
            return False
        names.add(ref)
    return True


# A context file holds at most 64 KiB (the contract's `register_steering_file` checks the same).
CONTEXT_FILE_BYTES = 65536


class CommandDesk:
    """Accept commands, context files and budget policies for a run, and read their receipts.

    A failure the desk or its contract function finds is answered as a refusal
    (`receipt_refusals`, U23); a receipt that is an outcome is the reply.

    Used by: ControlHandlers, RunHandlers (run_spend).
    Calls: CommandRows, BlobBytes, the wake of the run's scheduler.
    """

    def __init__(
        self,
        rows: CommandRows,
        custody: BlobBytes,
        wake: Callable[[str, UUID, str], Awaitable[None]],
        refusals: RefusalFactory,
    ) -> None:
        self.wake = wake
        self.rows = rows
        self.custody = custody
        self.refusals = refusals

    def _answer(self, receipt: Mapping[str, JsonValue]) -> CommandReply | Refusal:
        return refusal_for(receipt, self.refusals) or CommandReply(receipt)

    async def configure_policy(
        self, call: CallContext, policy: MoneyPolicy
    ) -> CommandReply | Refusal:
        # The edge has checked the sponsor's confirmation (`needs`, FV-D268's exception included).
        return self._answer(await self.rows.configure_policy(call, policy))

    async def read_command(self, call: CallContext, query: CommandLookup) -> CommandReply | Refusal:
        """A command's receipt. A command refused as stale is stored so; reading it is a reply,
        whose state says the command did nothing."""
        receipt = await self.rows.read_command(call, query)
        if receipt.get("state") == "unavailable":
            return self.refusals.make(
                "TARGET_UNAVAILABLE", why="No command of that id from that sender is yours to read."
            )
        if receipt.get("state") == STALE_COMMAND:
            receipt = {**receipt, "state": "stale"}
        return CommandReply(receipt)

    async def money_account(self, call: CallContext, query: MoneyLookup) -> CommandReply | Refusal:
        # The edge holds `after` and `through` to a bigint position; their order is this rule.
        if query.through is not None and query.through < query.after:
            return self.refusals.make(
                "ACT_INVALID", reason="through", why="`through` is before `after`."
            )
        return self._answer(await self.rows.money_account(call, query))

    async def register_file(self, call: CallContext, file: ContextFile) -> CommandReply | Refusal:
        if not valid_target(file.target):  # the edge holds `ref` and the text's length
            return self.refusals.make(
                "ACT_INVALID", reason="target", why="A context file is for one unit's attempt."
            )
        try:
            data = base64.b64decode(file.data_base64, validate=True)
        except (ValueError, binascii.Error):
            return self.refusals.make(
                "ACT_INVALID", reason="data_base64", why="`data_base64` is not base64."
            )
        if len(data) > CONTEXT_FILE_BYTES:
            return self.refusals.make(
                "ACT_INVALID", reason="size", why="The file is larger than 65,536 bytes."
            )
        digest = hash_bytes(data)
        grant = await self.rows.context_file(call, file.target, file.ref, digest, False)
        if grant.get("state") != "eligible":
            return self._answer(grant)
        actual = await self.custody.put(call.tenant, data, "application/octet-stream")
        if actual != digest:
            raise ValueError("Custody returned a different file digest")
        return self._answer(await self.rows.context_file(call, file.target, file.ref, digest, True))

    async def accept(self, call: CallContext, command: Command) -> CommandReply | Refusal:
        # The edge has checked a raise_budget's confirmation on its page (`needs_by_kind`).
        run_owned = command.kind in {"pause", "resume", "stop", "raise_budget"}
        target = command.target
        eligible = (
            target.attempt == 0 and target.generation == 1 and len(target.address) <= 900
            if run_owned
            else valid_target(target)
        )
        if not eligible:
            why = (
                "A command for the whole run is sent to attempt 0, generation 1."
                if run_owned
                else "A command for a unit names its attempt and generation, from 1."
            )
            return self.refusals.make("ACT_INVALID", reason="target", why=why)
        if not valid_command(command):
            return self.refusals.make(
                "ACT_INVALID", reason="payload", why=f"The payload does not fit a {command.kind}."
            )
        result = await self.rows.accept_command(call, command, hash_canonical(command))
        refused = refusal_for(result, self.refusals)
        if refused is not None:
            return refused
        if run_owned and result.get("state") == "applied":
            scopes = result.get("scopes", [""])
            if isinstance(scopes, list):
                for scope in scopes:
                    if isinstance(scope, str):
                        await self.wake(call.application, target.run_id, scope)
        return CommandReply({key: value for key, value in result.items() if key != "scopes"})
