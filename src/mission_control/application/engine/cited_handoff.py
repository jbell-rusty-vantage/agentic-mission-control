"""Read only the accepted producer attempts covered by a transfer writer's sealed grant."""

import json
from dataclasses import dataclass, field

from mission_control.application.ports.blob_custody_port import BlobScope
from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.application.record.session_recorder import SessionRecorder
from mission_control.domain.engine.canonical_json import hash_bytes, write_canonical
from mission_control.domain.engine.scheduler.state import RunId
from mission_control.domain.engine.sealed_plan import SealedPlan
from mission_control.domain.engine.unit_wire import UnitRef
from mission_control.domain.json_value import JsonValue
from mission_control.domain.record.redaction import redact
from mission_control.domain.surface.edge_types import TenantId

PAGE_SIZE = 2


@dataclass(frozen=True)
class CitedHandoffView:
    receiver: str
    sources: tuple[dict[str, JsonValue], ...]
    entries: tuple[dict[str, JsonValue], ...]
    omitted: int
    opened: set[int] = field(default_factory=set)

    def _render(self, offset: int) -> tuple[int, str]:
        # A resumed writer can reopen earlier pages, but cannot jump over an unseen page.
        if (
            type(offset) is not int
            or not 0 <= offset <= len(self.opened)
            or offset % PAGE_SIZE
            or (offset and offset >= len(self.entries))
        ):
            raise ValueError("Invalid transcript cursor")
        end = min(len(self.entries), offset + PAGE_SIZE)
        return end, json.dumps(
            {
                "recipient": self.receiver,
                "sources": self.sources,
                "entries": self.entries[offset:end],
                "omitted": self.omitted,
                "next": end if end < len(self.entries) else None,
            },
            ensure_ascii=False,
        )

    def page(self, offset: int) -> str:
        end, text = self._render(offset)
        self.opened.update(range(offset, end))
        return text

    def restore(self, raw: bytes) -> None:
        """Restore citation authority only for an unchanged page delivered to this writer."""
        try:
            payload = json.loads(raw)
            offset = payload["arguments"].get("offset", 0)
            end, expected = self._render(offset)
            actual = json.loads(payload["result"])
            if write_canonical(actual) != write_canonical(json.loads(expected)):
                raise ValueError("Prior transcript page changed")
        except (AttributeError, TypeError, ValueError, KeyError) as exc:
            raise ProviderRefused("CONFIGURATION_CHANGED", "handoff_transcript") from exc
        self.opened.update(range(offset, end))

    def valid(self, value: JsonValue) -> bool:
        if not isinstance(value, dict):
            return False
        sources = value.get("sources")
        if not isinstance(sources, list):
            return False
        if sorted(write_canonical(ref) for ref in sources) != sorted(
            write_canonical(ref) for ref in self.sources
        ):
            return False
        citations = {write_canonical(self.entries[index]["citation"]) for index in self.opened}
        citations.update(write_canonical(ref) for ref in self.sources)
        observations = value.get("observations")
        if not isinstance(observations, list):
            return False
        for row in observations:
            refs = row.get("citations") if isinstance(row, dict) else None
            if (
                not isinstance(refs, list)
                or not refs
                or any(write_canonical(ref) not in citations for ref in refs)
            ):
                return False
        return True


async def sealed_view(
    record: SessionRecorder, unit: UnitRef, plan: SealedPlan
) -> CitedHandoffView | None:
    grant = plan.handoff
    if grant is None:
        return None
    scope = BlobScope(TenantId(unit.tenant), unit.application)
    run = RunId(unit.run_id)
    sources: list[dict[str, JsonValue]] = []
    attempts: dict[tuple[str, int], int] = {}
    for entry in plan.entries:
        for src in entry.sources:
            if src.unit is None or not src.revision_id or not src.source_attempt:
                raise ProviderRefused("CONFIGURATION_CHANGED", "handoff_source")
            position = await record.port.revision_position(
                scope, run, src.unit, src.source_attempt, src.revision_id
            )
            if position is None:
                raise ProviderRefused("CONFIGURATION_CHANGED", "handoff_cutoff")
            ref: dict[str, JsonValue] = {
                "run": str(run),
                "address": src.unit,
                "attempt": src.source_attempt,
                "position": position,
                "kind": "revision",
                "id": src.revision_id,
            }
            if ref not in sources:
                sources.append(ref)
            if src.unit in grant.sources:
                key = (src.unit, src.source_attempt)
                attempts[key] = max(position, attempts.get(key, 0))
    viewed: list[dict[str, JsonValue]] = []
    remaining = grant.max_bytes
    omitted = 0
    for (address, attempt), cutoff in sorted(attempts.items()):
        prefix = f"{address}/attempt:{attempt}"
        cursor = None
        while True:
            batch = await record.port.unit_entries(scope, run, prefix, cursor, 32)
            for row in batch:
                if row.position > cutoff:
                    break
                # Only public, top-level MCP tool responses of the covered source are eligible.
                if (
                    row.state != "closed"
                    or row.kind != "tool_call"
                    or row.data_class is not None
                    or row.terms is not None
                    or not row.address.startswith(prefix + "/session:")
                    or not row.address.removeprefix(prefix + "/session:").isdecimal()
                    or not str(row.facts.get("tool", "")).startswith("mcp__")
                    or row.facts.get("status") != "ok"
                    or row.body is None
                    or row.body.state != "present"
                ):
                    continue
                if len(viewed) >= grant.max_entries or row.body.size > remaining:
                    omitted += 1
                    continue
                raw = (
                    row.inline
                    if row.inline is not None
                    else await record.custody.get(scope.tenant, row.body.hash)
                )
                if len(raw) != row.body.size or hash_bytes(raw) != row.body.hash:
                    raise ProviderRefused("CONFIGURATION_CHANGED", "handoff_source_body")
                payload = json.loads(redact(raw.decode("utf-8"), record.patterns))
                citation: dict[str, JsonValue] = {
                    "run": str(run),
                    "address": address,
                    "attempt": attempt,
                    "position": row.position,
                    "kind": "entry",
                    "id": f"{row.address}/entry:{row.seq}",
                }
                item: dict[str, JsonValue] = {
                    "citation": citation,
                    "tool": row.facts["tool"],
                    "result": payload["result"],
                }
                cost = max(row.body.size, len(write_canonical(item)))
                if cost > remaining:
                    omitted += 1
                    continue
                viewed.append(item)
                remaining -= cost
            if len(batch) < 32 or batch[-1].position >= cutoff:
                break
            cursor = batch[-1].position
    view = CitedHandoffView(grant.recipient, tuple(sources), tuple(viewed), omitted)
    # A resumed writer may cite the pages its prior drive actually received.
    writer_prefix = f"{unit.address}/attempt:{unit.attempt}"
    cursor = None
    while True:
        batch = await record.port.unit_entries(scope, run, writer_prefix, cursor, 32)
        for row in batch:
            if (
                row.state != "closed"
                or row.kind != "tool_call"
                or row.facts.get("tool") != "read_source_transcript"
                or row.facts.get("status") != "ok"
                or row.data_class is not None
                or row.terms is not None
                or not row.body
                or row.body.state != "present"
                or not row.address.startswith(writer_prefix + "/session:")
                or not row.address.removeprefix(writer_prefix + "/session:").isdecimal()
            ):
                continue
            raw = (
                row.inline
                if row.inline is not None
                else await record.custody.get(scope.tenant, row.body.hash)
            )
            if len(raw) != row.body.size or hash_bytes(raw) != row.body.hash:
                raise ProviderRefused("CONFIGURATION_CHANGED", "handoff_transcript_body")
            view.restore(raw)
        if len(batch) < 32:
            break
        cursor = batch[-1].position
    return view


async def verify_handoff_inputs(record: SessionRecorder, unit: UnitRef, plan: SealedPlan) -> None:
    entries = {entry.binding: entry for entry in plan.entries}
    for binding, bindings in (plan.handoff_checks or {}).items():
        expected = {
            (str(unit.run_id), src.unit, src.source_attempt, src.revision_id)
            for name in bindings
            for src in entries[name].sources
        }
        for note in entries[binding].sources:
            if note.hash is None:
                continue
            content = json.loads(await record.custody.get(TenantId(unit.tenant), note.hash))
            actual = {
                (ref["run"], ref["address"], ref["attempt"], ref["id"])
                for ref in content["sources"]
            }
            if actual != expected:
                raise ProviderRefused("CONFIGURATION_CHANGED", "handoff_revision")
