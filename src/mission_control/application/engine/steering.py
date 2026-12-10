"""Address next-turn messages and immutable custody files to a single live generation."""

import base64
import binascii
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Literal, Protocol
from uuid import UUID

from mission_control.application.ports.blob_custody_port import BlobBytes
from mission_control.domain.engine.canonical_json import hash_bytes, hash_canonical
from mission_control.domain.json_value import JsonValue
from mission_control.domain.surface.edge_types import CallContext, Handler, OperationEntry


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


class CommandDesk:
    def __init__(
        self,
        rows: CommandRows,
        custody: BlobBytes,
        wake: Callable[[str, UUID, str], Awaitable[None]],
        production: bool = True,
    ) -> None:
        self.wake = wake
        self.rows = rows
        self.custody = custody
        self.production = production

    def _policy_signer(self, call: CallContext) -> bool:
        """A sponsor sets their own policy with a fresh passkey on the page. Until step 3's
        sign-in page exists, an installation not marked for production also takes it from the
        person themself over the API (2026-12-10, FV-D268): without it no run with a money
        ceiling could start anywhere."""
        if call.transport == "page" and call.authority.get("passkey"):
            return True
        caller = call.actor_chain[-1]
        return (
            not self.production
            and call.transport == "api"
            and len(call.actor_chain) == 1
            and caller.kind == "person"
            and caller.principal == call.subject
        )

    async def configure_policy(self, call: CallContext, policy: MoneyPolicy) -> CommandReply:
        if not self._policy_signer(call):
            return CommandReply({"state": "fresh_assertion_required"})
        if not 0 <= policy.expected_version < 2**63:
            return CommandReply({"state": "invalid"})
        return CommandReply(await self.rows.configure_policy(call, policy))

    async def read_command(self, call: CallContext, query: CommandLookup) -> CommandReply:
        return CommandReply(await self.rows.read_command(call, query))

    async def money_account(self, call: CallContext, query: MoneyLookup) -> CommandReply:
        if not 0 <= query.after < 2**63 or (
            query.through is not None and not query.after <= query.through < 2**63
        ):
            return CommandReply({"state": "invalid"})
        return CommandReply(await self.rows.money_account(call, query))

    async def register_file(self, call: CallContext, file: ContextFile) -> CommandReply:
        if (
            not valid_target(file.target)
            or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", file.ref)
            or len(file.data_base64) > 87384
        ):
            return CommandReply({"state": "invalid"})
        try:
            data = base64.b64decode(file.data_base64, validate=True)
        except (ValueError, binascii.Error):
            return CommandReply({"state": "invalid"})
        if len(data) > 65536:
            return CommandReply({"state": "invalid"})
        digest = hash_bytes(data)
        grant = await self.rows.context_file(call, file.target, file.ref, digest, False)
        if grant.get("state") != "eligible":
            return CommandReply(grant)
        actual = await self.custody.put(call.tenant, data, "application/octet-stream")
        if actual != digest:
            raise ValueError("Custody returned a different file digest")
        return CommandReply(await self.rows.context_file(call, file.target, file.ref, digest, True))

    async def accept(self, call: CallContext, command: Command) -> CommandReply:
        if command.kind == "raise_budget" and (
            call.transport != "page"
            or not call.authority.get("passkey")
            or call.actor_chain[-1].kind != "person"
        ):
            return CommandReply({"state": "fresh_assertion_required"})
        run_owned = command.kind in {"pause", "resume", "stop", "raise_budget"}
        target = command.target
        eligible = (
            target.attempt == 0 and target.generation == 1 and len(target.address) <= 900
            if run_owned
            else valid_target(target)
        )
        if not eligible or not valid_command(command):
            return CommandReply({"state": "invalid"})
        result = await self.rows.accept_command(call, command, hash_canonical(command))
        if run_owned and result.get("state") == "applied":
            scopes = result.get("scopes", [""])
            if isinstance(scopes, list):
                for scope in scopes:
                    if isinstance(scope, str):
                        await self.wake(call.application, target.run_id, scope)
        return CommandReply({key: value for key, value in result.items() if key != "scopes"})


def command_entries(
    register_file: Handler, accept: Handler, policy: Handler, account: Handler, receipt: Handler
) -> tuple[OperationEntry, ...]:
    configure = OperationEntry(
        "configure_run_budget_policy",
        "act",
        frozenset({"person"}),
        True,
        ("mc.run-control",),
        "Budget and limiter",
        MoneyPolicy,
        CommandReply,
        "Set the signed-in sponsor's USD ceiling and price policy.",
        None,
        # On the API too, for the person themself on an installation not marked for production
        # (FV-D268); the page with a passkey everywhere.
        frozenset({"api", "page"}),
        None,
        policy,
    )
    return (
        configure,
        OperationEntry(
            "read_command",
            "read",
            frozenset({"person", "agent"}),
            False,
            ("mc.run-control",),
            "Command desk",
            CommandLookup,
            CommandReply,
            "Read the receipt for one addressed command.",
            "steer",
            frozenset({"api", "cli", "mcp", "page"}),
            None,
            receipt,
        ),
        OperationEntry(
            "read_money_account",
            "read",
            frozenset({"person"}),
            True,
            ("mc.run-control",),
            "Budget and limiter",
            MoneyLookup,
            CommandReply,
            "Read the run allocation, displayed budget tasks, sealed price and priced usage.",
            None,
            frozenset({"page", "api"}),
            None,
            account,
        ),
        *(
            OperationEntry(
                name,
                "act",
                frozenset({"agent", "person"}),
                False,
                ("mc.run-control",),
                "Command desk",
                request,
                CommandReply,
                summary,
                "steer",
                frozenset({"api", "cli", "mcp", "page"}),
                None,
                handler,
            )
            for name, request, summary, handler in (
                (
                    "register_context_file",
                    ContextFile,
                    "Attach immutable file bytes to one addressed generation.",
                    register_file,
                ),
                (
                    "accept_command",
                    Command,
                    "Apply a scoped run control or queue a command for the addressed generation.",
                    accept,
                ),
            )
        ),
    )
