"""Fence a paused workspace and return its selected file to the original generation."""

import asyncio
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, dataclass
from typing import Any, Protocol
from uuid import UUID

from mission_control.application.engine.steering import CommandTarget
from mission_control.application.people.page_acts import PersonReply
from mission_control.application.ports.blob_custody_port import BlobBytes
from mission_control.application.ports.faults import ServiceUnavailable
from mission_control.domain.engine.canonical_json import hash_canonical
from mission_control.domain.surface.edge_types import CallContext, Handler, OperationEntry


@dataclass(frozen=True)
class Workspace:
    target: CommandTarget
    sandbox: UUID


@dataclass(frozen=True)
class Takeover(Workspace):
    expected_epoch: int
    pause_ref: str


@dataclass(frozen=True)
class TakeoverReturn(Workspace):
    expected_epoch: int
    handoff: UUID
    filename: str
    digest: str


def fields(data: Workspace) -> dict[str, Any]:
    return {k: str(v) if isinstance(v, UUID) else v for k, v in asdict(data).items()} | {
        "target": asdict(data.target) | {"run_id": str(data.target.run_id)}
    }


class TransferRows(Protocol):
    async def transfer(
        self,
        call: CallContext,
        mode: str,
        act: str | None,
        value: dict[str, Any],
        observed: dict[str, Any],
    ) -> dict[str, Any]: ...


class Notebook(Protocol):
    def metadata(self, workspace: str, target: Mapping[str, object]) -> dict[str, Any]: ...
    def hold(self, workspace: str, epoch: int, act: str, subject: str) -> int: ...
    def export(
        self,
        workspace: str,
        epoch: int,
        handoff: str,
        subject: str,
        key: str,
        name: str,
        expected: str,
    ) -> tuple[bytes, str]: ...
    def regrant(self, workspace: str, key: str) -> int: ...
    def person(
        self,
        workspace: str,
        epoch: int,
        act: str,
        subject: str,
        edit: tuple[str, str, bytes] | None = None,
    ) -> dict[str, Any]: ...


class TakeoverDesk:
    def __init__(
        self,
        rows: TransferRows,
        book: Notebook | None,
        custody: BlobBytes,
        wake: Callable[[str, UUID, str], Awaitable[None]],
    ) -> None:
        self.rows, self.book, self.custody, self.wake = rows, book, custody, wake

    async def operate(self, call: CallContext, data: Workspace, mode: str) -> PersonReply:
        value = fields(data)
        if (
            self.book is None
            or call.actor_chain[-1].kind != "person"
            or call.actor_chain[-1].principal != call.subject
        ):
            return PersonReply({"state": "unavailable"})
        act_ref = call.authority.get("act")
        act = act_ref if isinstance(act_ref, str) else None
        if mode != "inspect" and (
            call.transport != "page"
            or not call.authority.get("passkey")
            or not isinstance(act, str)
        ):
            return PersonReply({"state": "fresh_assertion_required"})
        sandbox = str(data.sandbox)
        target = value["target"] | {"tenant": str(call.tenant)}

        async def step(name: str, observed: dict[str, Any] | None = None) -> dict[str, Any]:
            return await self.rows.transfer(call, name, act, value, observed or {})

        permitted = await step("inspect")
        if permitted.get("state") in ("unavailable", "MCF06"):
            return PersonReply(permitted)
        try:
            observed = await asyncio.to_thread(self.book.metadata, sandbox, target)
            if mode == "inspect":
                return PersonReply(permitted | observed)
            if isinstance(data, Takeover) and isinstance(act, str):
                result = await step("begin", observed)
                if result.get("state") == "revoking_agent":
                    await asyncio.to_thread(
                        self.book.hold, sandbox, data.expected_epoch, act, str(call.subject)
                    )
                    result = await step("held")
                return PersonReply(result)
            if not isinstance(data, TakeoverReturn) or not isinstance(act, str):
                return PersonReply({"state": "unavailable"})
            if not re.fullmatch("[A-Za-z][A-Za-z0-9_-]{0,63}", data.filename) or not re.fullmatch(
                "sha256:[0-9a-f]{64}", data.digest
            ):
                return PersonReply({"state": "invalid"})
            result = await step("return")
            if result.get("state") == "revoking_person":
                raw, after = await asyncio.to_thread(
                    self.book.export,
                    sandbox,
                    data.expected_epoch,
                    str(data.handoff),
                    str(call.subject),
                    act,
                    data.filename,
                    data.digest,
                )
                actual = await self.custody.put(call.tenant, raw, "application/octet-stream")
                if actual != data.digest:
                    raise ValueError("return digest differs")
                addition = {
                    "target": value["target"],
                    "kind": "add_context",
                    "payload": {
                        "attachments": [{"ref": data.filename, "hash": actual, "purpose": "source"}]
                    },
                }
                result = await step(
                    "attach", {"workspace_hash": after, "command_hash": hash_canonical(addition)}
                )
            if result.get("state") == "attaching_return":
                result = await step(
                    "resume",
                    {
                        "resume_hash": hash_canonical(
                            {"handoff": str(data.handoff), "pause": result["pause_ref"]}
                        )
                    },
                )
                if result.get("state") == "attaching_return" and result.get("resume_position"):
                    await self.wake(call.application, data.target.run_id, "")
                    for attempt in range(100):
                        observed = await step("admitted")
                        if observed.get("state") != "pending_admission":
                            break
                        if attempt % 10 == 9:
                            await self.wake(call.application, data.target.run_id, "")
                        await asyncio.sleep(0.1)
                    if observed.get("state") == "pending_admission":
                        raise ServiceUnavailable("unit_admission")
                    if observed.get("state") != "admitted":
                        return PersonReply(observed)
                    await asyncio.to_thread(self.book.regrant, sandbox, act)
                    result = await step("finish")
                    result["admission"] = observed["admission"]
                await self.wake(call.application, data.target.run_id, "")
            return PersonReply(result)
        except ValueError:
            return PersonReply({"state": "MCF06"})

    async def inspect(self, call: CallContext, data: Workspace) -> PersonReply:
        return await self.operate(call, data, "inspect")

    async def begin(self, call: CallContext, data: Takeover) -> PersonReply:
        return await self.operate(call, data, "begin")

    async def finish(self, call: CallContext, data: TakeoverReturn) -> PersonReply:
        return await self.operate(call, data, "return")


def takeover_entries(
    inspect: Handler, begin: Handler, finish: Handler
) -> tuple[OperationEntry, ...]:
    common: dict[str, Any] = {
        "principals": frozenset({"person"}),
        "person_only": True,
        "features": ("mc.run-control",),
        "owner": "Sandbox takeover",
        "reply": PersonReply,
        "group": None,
        "document_field": None,
    }
    return (
        OperationEntry(
            name="inspect_takeover",
            mode="read",
            request=Workspace,
            handler=inspect,
            summary="Read the capability epoch and transfer receipt of one authorized workspace.",
            surfaces=frozenset({"page", "api"}),
            **common,
        ),
        OperationEntry(
            name="begin_takeover",
            mode="act",
            request=Takeover,
            handler=begin,
            summary="Acquire the paused workspace and fence its previous capability.",
            surfaces=frozenset({"page"}),
            **common,
        ),
        OperationEntry(
            name="return_takeover",
            mode="act",
            request=TakeoverReturn,
            handler=finish,
            summary="Return the selected file and resume its matching workspace pause.",
            surfaces=frozenset({"page"}),
            **common,
        ),
    )
