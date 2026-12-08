"""Produce Chapter 13's system-owned outputs from the producing attempt's own records."""

from collections.abc import Sequence

from mission_control.application.ports.blob_custody_port import BlobScope
from mission_control.application.ports.provider_port import CollectedOutput, ProviderRefused
from mission_control.application.record.session_recorder import RecordSink, SessionRecorder
from mission_control.domain.agents.agent_configuration import WorkerConfiguration
from mission_control.domain.engine.canonical_json import hash_bytes, hash_canonical, write_canonical
from mission_control.domain.engine.scheduler.state import RunId
from mission_control.domain.json_value import JsonValue
from mission_control.domain.record.entry_types import EntryActor, StoredBody
from mission_control.domain.surface.edge_types import TenantId


async def write_standards(
    record: SessionRecorder,
    sink: RecordSink,
    config: WorkerConfiguration,
    names: Sequence[str],
    files: Sequence[CollectedOutput],
) -> None:
    unit = sink.batch.unit
    scope = BlobScope(TenantId(unit.tenant), unit.application)
    run = RunId(unit.run_id)
    contracts = {out.name: out for out in config.outputs if out.standard}
    for name in names:
        contract = contracts[name]
        if name == "notes":
            note = next((file for file in files if file.path == "/notes.md"), None)
            if not note:
                continue
            data = await record.custody.get(scope.tenant, note.hash)
            if len(data) != note.size or hash_bytes(data) != note.hash:
                raise ProviderRefused("INPUT_LOST", "notes")
            data.decode("utf-8")
            media = "text/markdown"
        elif name == "answers":
            answers = await record.port.attempt_answers(scope, run, unit.address, unit.attempt)
            if not answers:
                continue
            data, media = write_canonical(answers), "application/json"
        elif name == "trace":
            # Only the host can establish the purpose and revision of a knowledge event.
            events: list[JsonValue] = []
            cursor = None
            prefix = f"{unit.address}/attempt:{unit.attempt}"
            while True:
                batch = await record.port.unit_entries(scope, run, prefix, cursor, 32)
                for row in batch:
                    if (
                        row.kind not in {"knowledge_read", "knowledge_write"}
                        or row.actor.kind != "engine"
                        or row.state != "closed"
                    ):
                        continue
                    if (
                        not row.address.removeprefix(prefix + "/session:").isdecimal()
                        or not row.facts.get("purpose")
                        or not row.facts.get("served_revision")
                    ):
                        raise ProviderRefused("CONFIGURATION_CHANGED", "trace_member")
                    events.append(
                        {
                            "kind": row.kind,
                            "address": row.address,
                            "position": row.position,
                            "purpose": row.facts["purpose"],
                            "revision": row.facts["served_revision"],
                        }
                    )
                if len(batch) < 32:
                    break
                cursor = batch[-1].position
            index = write_canonical(events)
            digest = await record.custody.put(scope.tenant, index, "application/json")
            reads = sum(
                isinstance(event, dict) and event.get("kind") == "knowledge_read"
                for event in events
            )
            value = {
                "index": {"hash": digest, "size": len(index), "media_type": "application/json"},
                "source_count": len(events),
                "read_count": reads,
                "write_count": len(events) - reads,
                "packet_count": 0,
            }
            data, media = write_canonical(value), "application/json"
        else:
            raise ProviderRefused("CONFIGURATION_CHANGED", "standard_output")
        limit = getattr(contract, "max_bytes", None)
        if limit is not None and len(data) > limit:
            raise ProviderRefused("CONFIGURATION_CHANGED", "standard_output_size")
        digest = await record.custody.put(scope.tenant, data, media)
        await sink.open_and_close(
            "output_submitted",
            (f"engine-standard-{name}",),
            actor=EntryActor("engine", None),
            facts={
                "name": name,
                "facts": {},
                "request_hash": hash_canonical({"name": name, "hash": digest}),
                "contract": {"hash": hash_canonical(contract), "checks": [], "stated": {}},
            },
            body=StoredBody(digest, len(data), media),
        )
    await sink.flush()
