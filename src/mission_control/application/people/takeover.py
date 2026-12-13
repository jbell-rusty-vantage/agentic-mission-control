"""Fence a paused workspace and return its selected file to the original generation."""

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, dataclass
from typing import Any, Protocol
from uuid import UUID

from mission_control.application.control.receipt_refusals import (
    RECEIPT_REFUSALS,
    TAKEOVER_REFUSED,
    refusal_for,
)
from mission_control.application.engine.steering import CommandTarget
from mission_control.application.people.page_acts import PersonReply
from mission_control.application.ports.blob_custody_port import BlobBytes
from mission_control.application.ports.faults import ServiceUnavailable
from mission_control.application.refusals import RefusalFactory
from mission_control.domain.engine.canonical_json import hash_canonical
from mission_control.domain.surface.edge_types import CallContext, Refusal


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
    """Take over a paused workspace, return its file, or read its transfer (16, 22).

    A step the transfer's state does not allow, or a workspace no notebook serves, is refused
    (`receipt_refusals`, U23); the transfer's phase is the reply.

    Used by: ControlHandlers. Calls: TransferRows, Notebook, BlobBytes, the scheduler's wake.
    """

    def __init__(
        self,
        rows: TransferRows,
        book: Notebook | None,
        custody: BlobBytes,
        wake: Callable[[str, UUID, str], Awaitable[None]],
        refusals: RefusalFactory,
    ) -> None:
        self.rows, self.book, self.custody, self.wake = rows, book, custody, wake
        self.refusals = refusals

    async def operate(self, call: CallContext, data: Workspace, mode: str) -> PersonReply | Refusal:
        """The transfer step `mode` as a reply, or its refusal (see `_transfer`)."""
        if self.book is None:
            return self.refusals.make(
                "TAKEOVER_UNAVAILABLE",
                reason="no_notebook",
                why="This installation has no notebook configured for workspaces.",
            )
        try:
            result = await self._transfer(call, data, mode, self.book)
        except ValueError:
            result = {"state": TAKEOVER_REFUSED}
        return refusal_for(result, self.refusals) or PersonReply(result)

    async def _transfer(
        self, call: CallContext, data: Workspace, mode: str, book: Notebook
    ) -> dict[str, Any]:
        """Run the transfer's steps through the contract function and the notebook; the last
        step's receipt, which the caller maps. Over 60 lines: one ordered protocol of steps, each
        depending on the receipt before it (16, the takeover sequence)."""
        # The edge has checked the person acts as themself and, to begin or return, confirmed the
        # act on the page with a passkey (`needs`), so the authority names the act.
        value = fields(data)
        act = call.authority_reader.act
        sandbox = str(data.sandbox)
        target = value["target"] | {"tenant": str(call.tenant)}

        async def step(name: str, observed: dict[str, Any] | None = None) -> dict[str, Any]:
            return await self.rows.transfer(call, name, act, value, observed or {})

        permitted = await step("inspect")
        if permitted.get("state") in RECEIPT_REFUSALS:
            return permitted
        observed = await asyncio.to_thread(book.metadata, sandbox, target)
        if mode == "inspect":
            return permitted | observed
        if isinstance(data, Takeover) and isinstance(act, str):
            result = await step("begin", observed)
            if result.get("state") == "revoking_agent":
                await asyncio.to_thread(
                    book.hold, sandbox, data.expected_epoch, act, str(call.subject)
                )
                result = await step("held")
            return result
        if not isinstance(data, TakeoverReturn) or not isinstance(act, str):
            # The edge lets begin and return through only with a confirmed act: a defect here.
            raise RuntimeError(f"takeover step {mode} without its request or its act")
        result = await step("return")
        if result.get("state") == "revoking_person":
            raw, after = await asyncio.to_thread(
                book.export,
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
                    return observed
                await asyncio.to_thread(book.regrant, sandbox, act)
                result = await step("finish")
                result["admission"] = observed["admission"]
            await self.wake(call.application, data.target.run_id, "")
        return result

    async def inspect(self, call: CallContext, data: Workspace) -> PersonReply | Refusal:
        return await self.operate(call, data, "inspect")

    async def begin(self, call: CallContext, data: Takeover) -> PersonReply | Refusal:
        return await self.operate(call, data, "begin")

    async def finish(self, call: CallContext, data: TakeoverReturn) -> PersonReply | Refusal:
        return await self.operate(call, data, "return")
