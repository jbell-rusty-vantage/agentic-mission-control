"""Compile workflow exports and same-scope transfer-writer grants (13 §§5, 7)."""

from collections.abc import Mapping, Sequence
from typing import ClassVar, Literal, get_args

from mission_control.domain.engine.compiler.accepted_names import find_item
from mission_control.domain.engine.compiler.compile_types import (
    Address,
    CodeEntry,
    CompileWorld,
    FragmentReference,
    ResolvedGraph,
    ResolvedStage,
)
from mission_control.domain.engine.compiler.export_targets import publications, route, target_name
from mission_control.domain.engine.compiler.findings import DraftFinding, Remedy
from mission_control.domain.engine.compiler.manifest_pointer import join
from mission_control.domain.engine.compiler.manifest_types import Form, JsonPointer, Ref
from mission_control.domain.engine.compiler.registry.registered_check import StaticFragment

OWNER = "13-transfer-and-outputs"
KEY = {"type": "string", "pattern": "^[a-zA-Z_][a-zA-Z0-9_-]*$"}
KEYS = {"type": "array", "minItems": 1, "uniqueItems": True, "items": KEY}
HANDOFF = {
    "type": "object",
    "additionalProperties": False,
    "required": ["stage", "bindings", "transcript"],
    "properties": {
        "stage": KEY,
        "bindings": KEYS,
        "transcript": {
            "type": "object",
            "additionalProperties": False,
            "required": ["sources", "max_entries", "max_bytes"],
            "properties": {
                "sources": KEYS,
                "max_entries": {"type": "integer", "minimum": 0, "maximum": 8},
                "max_bytes": {"type": "integer", "minimum": 0, "maximum": 8192},
            },
        },
    },
}

EXPORTS = StaticFragment(
    OWNER,
    "workflow",
    {
        "properties": {
            "exports": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["name", "from", "form"],
                    "properties": {
                        "name": KEY,
                        "from": {
                            "type": "string",
                            "pattern": "^[a-zA-Z_][a-zA-Z0-9_-]*\\.[a-zA-Z_][a-zA-Z0-9_-]*$",
                        },
                        "form": {"enum": list(get_args(Form))},
                        "required": {"type": "boolean"},
                        "after": KEYS,
                        "publish": {
                            "type": "array",
                            "minItems": 1,
                            "maxItems": 16,
                            "items": {
                                "type": "object",
                                "additionalProperties": False,
                                "required": ["to"],
                                "properties": {
                                    "to": {"enum": ["application", "knowledge"]},
                                    "as": KEY,
                                    "claims": {"type": "string"},
                                    "when": {"type": "string"},
                                },
                                "oneOf": [
                                    {
                                        "properties": {"to": {"const": "application"}},
                                        "required": ["as"],
                                        "not": {"required": ["claims"]},
                                    },
                                    {
                                        "properties": {"to": {"const": "knowledge"}},
                                        "required": ["claims"],
                                        "not": {"required": ["as"]},
                                    },
                                ],
                            },
                        },
                        "media_type": {"type": "string"},
                        "schema": {
                            "type": "string",
                            "pattern": "^schema:[a-z0-9][a-z0-9_-]*@([0-9][0-9a-z.]*|latest)$",
                        },
                    },
                },
            }
        }
    },
    references=(
        FragmentReference("exports/*/from", "output"),
        FragmentReference("exports/*/schema", "catalog_item"),
    ),
)

TRANSFER_CODES = (
    CodeEntry(
        "EXPORT_INVALID",
        "refusal",
        OWNER,
        ("name", "source", "contract", "guard", "destination"),
        "fixable",
        False,
        "The export must identify one declared root output with a compatible contract.",
        "Use a unique name and the declared source and type.",
    ),
    CodeEntry(
        "HANDOFF_INVALID",
        "refusal",
        OWNER,
        ("role", "target", "coverage", "forward", "contract"),
        "fixable",
        False,
        "The transfer writer must cover the receiver's declared sources.",
        "Use an independent same-scope writer with matching inputs and a cited result.",
    ),
)


def finding(code: CodeEntry, reason: str, where: JsonPointer, message: str) -> DraftFinding:
    return DraftFinding(
        code.code, reason, where, message, code.meaning, Remedy(code.what_to_change)
    )


def export_findings(graph: ResolvedGraph, world: CompileWorld) -> list[DraftFinding]:
    findings = []
    rows = graph.workflow_fields.get("exports")
    seen: set[str] = set()
    for row in rows if isinstance(rows, list) else ():
        if not isinstance(row, dict) or not all(
            isinstance(row.get(k), str) for k in ("from", "name", "form")
        ):
            continue
        root = join("", "workflow", "exports")
        name = row["name"]
        if name in seen:
            findings.append(finding(TRANSFER_CODES[0], "name", root, f"Duplicate export `{name}`."))
            continue
        seen.add(name)
        where = join(root, name)
        targets: set[str] = set()
        publish = row.get("publish")
        for index, spec in enumerate(publish if isinstance(publish, list) else ()):
            if not isinstance(spec, dict):
                continue
            target = target_name(spec)
            grant = route(world, target)
            error = None
            if not grant or target in targets:
                error = f"No unique installed publication grant for {target!r}."
            elif "when" in spec and spec["when"] != row["from"] + ".changed":
                error = "The condition must name this export's changed fact."
            elif not row.get("after") or not row.get("required", True):
                error = "This publisher requires a required export guarded by a signed checkpoint."
            elif target == "knowledge":
                claims = spec.get("claims")
                producer, _, field = (
                    claims.partition(".") if isinstance(claims, str) else ("", "", "")
                )
                source_stage = graph.stages.get(Address(producer))
                port = source_stage.outputs.outputs.get(field) if source_stage else None
                if not port or port.form not in ("collection", "structured"):
                    error = "Declare a collection or structured output for the knowledge claims."
                for address in row.get("after", ()):
                    review = (
                        graph.stages.get(Address(address)) if isinstance(address, str) else None
                    )
                    packet = review.decl.kind_fields.get("packet") if review else None
                    if not isinstance(packet, list) or claims not in packet:
                        error = "The guard must display the report and selected claims revision."
            targets.add(target)
            if error:
                findings.append(
                    finding(TRANSFER_CODES[0], "destination", join(where, "publish", index), error)
                )
        after = row.get("after")
        for index, guard in enumerate(after if isinstance(after, list) else ()):
            checkpoint = graph.stages.get(Address(guard)) if isinstance(guard, str) else None
            packet = checkpoint.decl.kind_fields.get("packet") if checkpoint else None
            if (
                not checkpoint
                or checkpoint.decl.kind != "checkpoint"
                or (not isinstance(packet, list) or row["from"] not in packet)
            ):
                findings.append(
                    finding(
                        TRANSFER_CODES[0],
                        "guard",
                        join(where, "after", index),
                        f"Checkpoint {guard!r} must display export source {row['from']!r}.",
                    )
                )
        source, _, output = row["from"].partition(".")
        stage = graph.stages.get(Address(source))
        contract = stage.outputs.outputs.get(output) if stage and "/" not in source else None
        if contract is None:
            # The registered output reference reports an unresolved name with a repair.
            continue
        schema = (
            find_item(world, Ref(row["schema"])) if isinstance(row.get("schema"), str) else None
        )
        if (
            row["form"] != contract.form
            or row.get("media_type", contract.media_type) != contract.media_type
            or (
                schema is not None
                and (contract.schema is None or schema.hash != contract.schema.hash)
            )
        ):
            findings.append(
                finding(
                    TRANSFER_CODES[0],
                    "contract",
                    where,
                    f"Export `{name}` disagrees with `{row['from']}`'s contract.",
                )
            )
    return findings


def handoff_findings(writer: ResolvedStage, graph: ResolvedGraph) -> list[DraftFinding]:
    fields = writer.decl.kind_fields
    block = fields.get("handoff_for")
    condense = fields.get("role") == "condense"
    if block is None and not condense:
        return []
    where = join(writer.where, "handoff_for")

    def refuse(reason: str, message: str, *path: str) -> list[DraftFinding]:
        return [finding(TRANSFER_CODES[1], reason, join(where, *path), message)]

    if not condense or not isinstance(block, dict):
        return refuse("role", "A condense stage requires its own handoff_for declaration.")
    parent, separator, _ = writer.address.rpartition("/")
    target = graph.stages.get(Address(parent + separator + str(block.get("stage"))))
    if (
        target is None
        or target.address == writer.address
        or target.decl.kind != "agent"
        or target.decl.kind_fields.get("role") == "condense"
    ):
        return refuse(
            "target",
            "The receiver must be another same-scope agent outside any handoff chain.",
            "stage",
        )
    targets = {need.binding: need for need in target.needs}
    granted: set[str] = set()
    covered_inputs: set[str] = set()
    bindings = block.get("bindings")
    for name in bindings if isinstance(bindings, list) else ():
        need = targets.get(name)
        if need is None or not any(
            need.binding_form == source.binding_form
            and need.select == source.select
            and [s.source for s in need.sources] == [s.source for s in source.sources]
            for source in writer.needs
        ):
            return refuse(
                "coverage", f"The writer cannot cover receiver binding `{name}`.", "bindings"
            )
        granted.update(
            s.source.partition(".")[0] for s in need.sources if not s.source.startswith("inputs.")
        )
        covered_inputs.update(s.source for s in need.sources)
    if any(source.source not in covered_inputs for need in writer.needs for source in need.sources):
        return refuse(
            "coverage", "A writer input is outside the receiver's selected bindings.", "bindings"
        )
    transcript = block.get("transcript")
    if (
        target.decl.kind_fields.get("role") == "judge"
        and isinstance(transcript, dict)
        and transcript.get("sources")
    ):
        return refuse(
            "coverage",
            "An independent judge cannot receive the producer's transcript.",
            "transcript",
            "sources",
        )
    if (
        isinstance(transcript, dict)
        and isinstance(transcript.get("sources"), list)
        and not all(isinstance(key, str) and key in granted for key in transcript["sources"])
    ):
        return refuse(
            "coverage",
            "A transcript source is outside the receiver's covered bindings.",
            "transcript",
            "sources",
        )
    outputs = [output for output in writer.outputs.outputs.values() if not output.standard]
    if (
        len(outputs) != 1
        or outputs[0].form != "structured"
        or not outputs[0].required
        or not outputs[0].schema
        or outputs[0].schema.ref != "schema:cited-handoff@1"
        or outputs[0].max_bytes is None
        or outputs[0].max_bytes > 2048
    ):
        return refuse(
            "contract", "The writer must submit one required cited handoff of at most 2,048 bytes."
        )
    source = f"{writer.decl.key}.{outputs[0].name}"
    if not any(s.source == source for need in target.needs for s in need.sources):
        return refuse("forward", "The receiving stage must bind the writer's output.", "stage")
    return []


class TransferContracts:
    name = "transfer_contracts"
    owner = OWNER
    phase: ClassVar[Literal["compile"]] = "compile"
    codes = tuple(entry.code for entry in TRANSFER_CODES)

    def lookup_keys(self, document: Mapping[str, object], world: CompileWorld) -> Sequence[str]:
        workflow = document.get("workflow")
        return (
            tuple(sorted({target_name(t) for _, t in publications(workflow)}))
            if isinstance(workflow, Mapping)
            else ()
        )

    def run(self, graph: ResolvedGraph, world: CompileWorld) -> Sequence[DraftFinding]:
        findings = export_findings(graph, world)
        for stage in graph.stages.values():
            if stage.whole and stage.decl.kind == "agent":
                findings.extend(handoff_findings(stage, graph))
        return findings
