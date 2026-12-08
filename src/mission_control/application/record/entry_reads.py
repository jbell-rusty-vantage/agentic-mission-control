"""The bounded session record reads of 07 Â§7.6, shared by the generated surfaces."""

from __future__ import annotations

import base64
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal
from uuid import UUID

from mission_control.application.authoring.operation_refusal import operation_refusal
from mission_control.application.ports.blob_custody_port import BlobBytes, BlobLost, BlobScope
from mission_control.application.ports.session_recorder_port import SessionRecorderPort
from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.engine.compiler.findings import Refusal
from mission_control.domain.engine.compiler.registry.compiler_registries import CompilerRegistries
from mission_control.domain.engine.scheduler.state import RunId
from mission_control.domain.json_value import JsonValue
from mission_control.domain.record.entry_address import parse_read_address
from mission_control.domain.record.entry_body import is_text
from mission_control.domain.record.entry_types import (
    AbandonReason,
    BodyPointer,
    CatalogUse,
    EntryActor,
    EntryRow,
    EntryState,
    Level,
    Terms,
    Trust,
)
from mission_control.domain.record.redaction import RedactionPatterns, redact
from mission_control.domain.surface.edge_types import CallContext, Handler, OperationEntry
from mission_control.domain.surface.surface_generator import to_json


@dataclass(frozen=True)
class ListEntriesRequest:
    run_id: UUID
    address: str = ""
    after: int | None = None
    limit: Literal[10, 25, 100] = 25
    budget: Literal[2000, 8000, 32000] = 8000


@dataclass(frozen=True)
class EntryLine:
    address: str
    key: str
    position: int
    seq: int
    kind: str
    kind_version: int
    state: EntryState
    time: datetime
    actor: EntryActor
    facts: Mapping[str, JsonValue]
    uses: tuple[CatalogUse, ...]
    body: BodyPointer | None
    excerpt: str | None
    trust: Trust
    data_class: str | None
    level: Level | None
    level_note: str | None
    terms: Terms | None
    filled_in: bool
    reopened: int
    abandoned_reason: AbandonReason | None
    after_point: str | None
    cause: Mapping[str, JsonValue] | None


def _line(row: EntryRow, patterns: RedactionPatterns) -> EntryLine:
    return EntryLine(
        f"{row.address}/entry:{row.seq}",
        row.key,
        row.position,
        row.seq,
        row.kind,
        row.kind_version,
        row.state,
        row.time,
        row.actor,
        row.facts,
        row.uses,
        row.body,
        redact(row.excerpt, patterns) if row.excerpt is not None else None,
        row.trust,
        row.data_class,
        row.level,
        row.level_note,
        row.terms,
        row.filled_in,
        row.reopened,
        row.abandoned_reason,
        row.after_point,
        row.cause,
    )


@dataclass(frozen=True)
class ListEntriesReply:
    run_id: UUID
    address: str
    sessions: tuple[str, ...]
    sessions_more: int
    entries: tuple[EntryLine, ...]
    next: int | None
    over_budget: bool
    chars: int


@dataclass(frozen=True)
class OpenRequest:
    run_id: UUID
    address: str
    offset: int = 0
    limit: Literal[2000, 8000, 32000] = 8000


@dataclass(frozen=True)
class OpenReply:
    run_id: UUID
    address: str
    hash: Hash
    size: int
    media_type: str
    state: Literal["present", "expired", "deleted", "not_kept"]
    offset: int
    text: str | None
    base64: str | None
    next: int | None
    redacted: bool
    chars: int


@dataclass(frozen=True)
class RevisionRequest:
    run_id: UUID
    address: str
    attempt: int
    output: str
    revision: int


@dataclass(frozen=True)
class RevisionReply:
    state: Literal["available", "absent"]
    revision: Mapping[str, JsonValue] | None


@dataclass(frozen=True)
class OutputBodyRequest(RevisionRequest):
    offset: int = 0
    limit: int = 65536


@dataclass(frozen=True)
class OutputBodyReply:
    state: Literal["available", "unavailable", "absent"]
    revision_ref: str | None = None
    availability: str | None = None
    hash: str | None = None
    total_bytes: int | None = None
    offset: int | None = None
    returned_bytes: int | None = None
    data_base64: str | None = None
    next_offset: int | None = None


@dataclass(frozen=True)
class CutLines:
    kept: tuple[str, ...]
    left_out: int
    over_budget: bool


def cut_lines(lines: Sequence[str], budget: int) -> CutLines:
    used = 0
    for index, line in enumerate(lines):
        used += len(line) + int(index > 0)
        if used > budget:
            kept = max(1, index)
            return CutLines(tuple(lines[:kept]), len(lines) - kept, index == 0)
    return CutLines(tuple(lines), 0, False)


def _json(value: object) -> str:
    return json.dumps(to_json(value), ensure_ascii=False, separators=(",", ":"))


def _measured[T: (OpenReply, ListEntriesReply)](reply: T) -> T:
    # Replacing the zero in chars adds one character per additional decimal digit.
    base = len(_json(reply)) - len(str(reply.chars))
    size = base + 1
    while size != base + len(str(size)):
        size = base + len(str(size))
    return replace(reply, chars=size)


def _slice(
    reply: OpenReply, data: bytes, limit: int, patterns: RedactionPatterns
) -> OpenReply | None:
    offset = reply.offset
    textual = is_text(reply.media_type, data)
    redacted = False
    if textual:
        original = data.decode("utf-8")
        clean = redact(original, patterns)
        redacted = clean != original
        data = clean.encode("utf-8")
    if offset > len(data):
        return None
    end = min(offset + limit, len(data))
    if textual:
        while offset < len(data) and data[offset] & 0xC0 == 0x80:
            offset += 1
        while end < len(data) and data[end] & 0xC0 == 0x80:
            end -= 1
    piece = data[offset:end]
    return _measured(
        replace(
            reply,
            size=len(data),
            offset=offset,
            next=end if end < len(data) else None,
            text=piece.decode("utf-8") if textual else None,
            base64=None if textual else base64.b64encode(piece).decode("ascii"),
            redacted=redacted,
        )
    )


@dataclass(frozen=True)
class StageHoldRequest:
    run_id: UUID
    address: str
    attempt: int


@dataclass(frozen=True)
class ChoiceRequest:
    request_ref: UUID
    version: int
    choice: str


@dataclass(frozen=True)
class ChoiceReply:
    receipt: Mapping[str, JsonValue]


class EntryReads:
    def __init__(
        self,
        rows: SessionRecorderPort,
        custody: BlobBytes,
        patterns: RedactionPatterns,
        registries: CompilerRegistries,
        wake_command: Callable[[str, UUID, str], Awaitable[None]] | None = None,
    ) -> None:
        self.port = rows
        self.custody = custody
        self.patterns = patterns
        self.registries = registries
        self.wake_command = wake_command

    async def read_stage_hold(self, call: CallContext, request: StageHoldRequest) -> ChoiceReply:
        if (
            len(call.actor_chain) != 1
            or call.actor_chain[0].kind != "person"
            or (
                call.actor_chain[0].principal != call.subject
                or not 0 < request.attempt < 2**31
                or not 0 < len(request.address.encode()) <= 900
            )
        ):
            return ChoiceReply({"state": "unavailable"})
        result = await self.port.read_stage_hold(
            BlobScope(call.tenant, call.application),
            request.run_id,
            request.address,
            request.attempt,
            call.subject,
        )
        return ChoiceReply(result)

    async def apply_request_answer(self, call: CallContext, request: ChoiceRequest) -> ChoiceReply:
        actor = call.actor_chain[-1]
        if (
            len(call.actor_chain) != 1
            or actor.kind != "person"
            or actor.principal != call.subject
            or not 0 < request.version < 2**31
            or not 0 < len(request.choice.encode()) <= 1024
        ):
            return ChoiceReply({"state": "unavailable"})
        receipt = await self.port.apply_request_answer(
            BlobScope(call.tenant, call.application),
            request.request_ref,
            request.version,
            actor.principal,
            request.choice,
        )
        reply = dict(receipt)
        target = reply.pop("wake", None)
        if self.wake_command and isinstance(target, dict):
            run, scope = target.get("run_id"), target.get("scope")
            if isinstance(run, str) and isinstance(scope, str):
                await self.wake_command(call.application, UUID(run), scope)
        return ChoiceReply(reply)

    async def read_output_revision(
        self, call: CallContext, request: RevisionRequest
    ) -> RevisionReply:
        if not (0 < request.revision < 2**31 and 0 < request.attempt < 2**31):
            return RevisionReply("absent", None)
        row = await self.port.output_revision(
            BlobScope(call.tenant, call.application),
            RunId(request.run_id),
            request.address,
            request.attempt,
            request.output,
            request.revision,
            call.catalog_principal,
        )
        return RevisionReply("available" if row else "absent", row)

    async def read_output_body(
        self, call: CallContext, request: OutputBodyRequest
    ) -> OutputBodyReply | Refusal:
        if request.offset < 0 or not 1 <= request.limit <= 65536:
            return operation_refusal(self.registries, "SLICE_OUT_OF_RANGE")
        row = (await self.read_output_revision(call, request)).revision
        if row is None:
            return OutputBodyReply("absent")
        ref, availability = str(row["revision_id"]), str(row["availability"])
        if availability != "present":
            return OutputBodyReply("unavailable", ref, availability)
        digest = str(row["hash"])
        try:
            data = await self.custody.get(call.tenant, digest)
        except BlobLost as error:
            return OutputBodyReply("unavailable", ref, error.state)
        start, stop = request.offset, request.offset + request.limit
        piece = data[start:stop]
        return OutputBodyReply(
            "available",
            ref,
            availability,
            digest,
            len(data),
            start,
            len(piece),
            base64.b64encode(piece).decode("ascii"),
            stop if stop < len(data) else None,
        )

    async def list_entries(
        self, call: CallContext, request: ListEntriesRequest
    ) -> ListEntriesReply | Refusal:
        address = parse_read_address(request.address)
        if address is None or address.entry is not None:
            reason = "grammar" if address is None else "entry_address"
            return operation_refusal(self.registries, "ADDRESS_INVALID", reason)
        scope = BlobScope(call.tenant, call.application)
        run_id = RunId(request.run_id)
        if not await self.port.record_permitted(
            scope, run_id, call.actor_chain[-1].principal, address.address
        ):
            return operation_refusal(self.registries, "ENTRY_NOT_FOUND", "no_entry")
        after = request.after
        if after is not None:
            after = max(0, min(after, 2**63 - 1))
        rows = await self.port.unit_entries(scope, run_id, address.address, after, request.limit)
        sessions: tuple[str, ...] = ()
        if request.after is None:
            sessions = tuple(
                s
                for s in await self.port.run_sessions(scope, run_id)
                if not address.address
                or s == address.address
                or s.startswith(address.address + "/")
            )
        reserved = 10**19
        page = ListEntriesReply(
            run_id,
            request.address,
            sessions[:25],
            max(0, len(sessions) - 25),
            (),
            reserved,
            False,
            reserved,
        )
        lines = tuple(_line(row, self.patterns) for row in rows)
        cut = cut_lines([_json(line) for line in lines], request.budget - len(_json(page)))
        kept = lines[: len(cut.kept)]
        cursor = kept[-1].position if cut.left_out or len(rows) == request.limit else None
        page = _measured(replace(page, entries=kept, next=cursor, chars=0))
        if len(kept) == 1 and page.chars > request.budget:
            return _measured(replace(page, over_budget=True))
        return page

    async def open_body(self, call: CallContext, request: OpenRequest) -> OpenReply | Refusal:
        address = parse_read_address(request.address)
        if address is None or address.entry is None:
            return operation_refusal(self.registries, "ADDRESS_INVALID", "not_entry")
        if request.offset < 0:
            return operation_refusal(self.registries, "SLICE_OUT_OF_RANGE")
        scope = BlobScope(call.tenant, call.application)
        if not await self.port.record_permitted(
            scope, request.run_id, call.actor_chain[-1].principal, address.address
        ):
            return operation_refusal(self.registries, "ENTRY_NOT_FOUND", "no_entry")
        # The SQL seq parameter is an integer. A larger number cannot name an entry.
        rows = (
            ()
            if address.entry > 2**31 - 1
            else await self.port.session_entries(
                BlobScope(call.tenant, call.application),
                RunId(request.run_id),
                address.address,
                address.entry - 1,
                1,
            )
        )
        if not rows or rows[0].seq != address.entry:
            return operation_refusal(self.registries, "ENTRY_NOT_FOUND", "no_entry")
        row = rows[0]
        if row.kind == "reasoning" or row.data_class is not None or row.terms is not None:
            return operation_refusal(self.registries, "ENTRY_NOT_FOUND", "no_entry")
        body = row.body
        if body is None:
            return operation_refusal(self.registries, "ENTRY_NOT_FOUND", "no_body")
        if body.state == "lost":
            return operation_refusal(self.registries, "BODY_LOST")
        reply = OpenReply(
            request.run_id,
            request.address,
            body.hash,
            body.size,
            body.media_type,
            body.state,
            request.offset,
            None,
            None,
            None,
            False,
            0,
        )
        if body.state != "present":
            return _measured(reply)
        data = row.inline
        if data is None:
            try:
                data = await self.custody.get(call.tenant, body.hash)
            except BlobLost as error:
                if error.state == "expired" or error.state == "deleted":
                    return _measured(
                        replace(reply, state="expired" if error.state == "expired" else "deleted")
                    )
                return operation_refusal(self.registries, "BODY_LOST")
        return _slice(reply, data, request.limit, self.patterns) or operation_refusal(
            self.registries, "SLICE_OUT_OF_RANGE"
        )


def entry_read_entries(
    list_entries: Handler,
    open_body: Handler,
    read_revision: Handler,
    read_output_body: Handler,
    answer_choice: Handler,
    read_hold: Handler,
) -> tuple[OperationEntry, ...]:
    return (
        OperationEntry(
            name="list_entries",
            mode="read",
            principals=frozenset({"person", "agent"}),
            person_only=False,
            features=("mc.observe-explain",),
            owner="Session recorder",
            request=ListEntriesRequest,
            reply=ListEntriesReply,
            group="launch_and_watch",
            summary=(
                "List the entries under an address of a run in position order, "
                "with excerpts, one page at a time."
            ),
            surfaces=frozenset({"api", "mcp", "cli"}),
            document_field=None,
            handler=list_entries,
        ),
        OperationEntry(
            name="open",
            mode="read",
            principals=frozenset({"person", "agent"}),
            person_only=False,
            features=("mc.observe-explain",),
            owner="Session recorder",
            request=OpenRequest,
            reply=OpenReply,
            group="launch_and_watch",
            summary="Open one entry's body by its address, one slice at a time.",
            surfaces=frozenset({"api", "mcp", "cli"}),
            document_field=None,
            handler=open_body,
        ),
        OperationEntry(
            name="read_output_revision",
            mode="read",
            principals=frozenset({"person", "agent"}),
            person_only=False,
            features=("mc.observe-explain",),
            owner="Output ledger",
            request=RevisionRequest,
            reply=RevisionReply,
            group="launch_and_watch",
            summary="Read the custody, checks and decision position of one exact output revision.",
            surfaces=frozenset({"api", "mcp", "cli"}),
            document_field=None,
            handler=read_revision,
        ),
        OperationEntry(
            name="read_output_body",
            mode="read",
            principals=frozenset({"person", "agent"}),
            person_only=False,
            features=("mc.observe-explain",),
            owner="Output ledger",
            request=OutputBodyRequest,
            reply=OutputBodyReply,
            group="launch_and_watch",
            summary="Open up to 65,536 exact bytes of an authorized output revision.",
            surfaces=frozenset({"api", "mcp", "cli"}),
            document_field=None,
            handler=read_output_body,
        ),
        OperationEntry(
            name="apply_request_answer",
            mode="act",
            principals=frozenset({"person"}),
            person_only=True,
            features=("mc.observe-explain",),
            owner="Session recorder",
            request=ChoiceRequest,
            reply=ChoiceReply,
            group="launch_and_watch",
            summary="Answer a versioned stage decision addressed to the signed-in person.",
            surfaces=frozenset({"api", "mcp", "cli", "page"}),
            document_field=None,
            handler=answer_choice,
        ),
        OperationEntry(
            name="read_stage_hold",
            mode="read",
            principals=frozenset({"person"}),
            person_only=True,
            features=("mc.observe-explain",),
            owner="Session recorder",
            request=StageHoldRequest,
            reply=ChoiceReply,
            group="launch_and_watch",
            summary="Read the versioned terminal hold assigned to the signed-in reviewer.",
            surfaces=frozenset({"api", "mcp", "cli"}),
            document_field=None,
            handler=read_hold,
        ),
    )
