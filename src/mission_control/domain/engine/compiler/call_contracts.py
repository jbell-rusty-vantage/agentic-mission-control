"""Resolve a covered call's declared interface from its immutable published item."""

from collections.abc import Mapping, Sequence
from typing import ClassVar, Literal, cast, get_args

from mission_control.domain.engine.compiler.accepted_names import find_item
from mission_control.domain.engine.compiler.compile_types import (
    Address,
    CodeEntry,
    CompileWorld,
    ResolvedGraph,
    ResolvedOutputContract,
    Schema,
)
from mission_control.domain.engine.compiler.findings import DraftFinding, Remedy
from mission_control.domain.engine.compiler.manifest_pointer import join
from mission_control.domain.engine.compiler.manifest_types import Form, Ref, StageDecl
from mission_control.domain.engine.compiler.registry.registered_check import StaticFragment

OWNER = "12-kinds-of-stage"
CALL_INTERFACE = CodeEntry(
    "CALL_INTERFACE_INVALID",
    "refusal",
    OWNER,
    ("publication", "input", "type"),
    "fixable",
    False,
    "A covered call must match the admitted workflow interface.",
    "Bind its required inputs to compatible outputs and use a published version.",
)


class CallFragment(StaticFragment):
    def promises(
        self, stage: StageDecl, world: CompileWorld | None
    ) -> Mapping[str, ResolvedOutputContract]:
        written = stage.kind_fields.get("workflow")
        item = find_item(world, Ref(written)) if isinstance(written, str) else None
        if item is None:
            return {}
        exports = item.body.get("exports")
        promises = {}
        for value in exports if isinstance(exports, list) else ():
            if (
                not isinstance(value, dict)
                or not isinstance(value.get("name"), str)
                or value.get("form") not in get_args(Form)
            ):
                continue
            ref = value.get("schema")
            schema_item = find_item(world, Ref(ref)) if isinstance(ref, str) else None
            document = schema_item.body.get("document") if schema_item else None
            schema = (
                Schema(schema_item.ref, schema_item.hash, document)
                if schema_item and isinstance(document, dict)
                else None
            )
            name = value["name"]
            promises[name] = ResolvedOutputContract(
                Address(stage.key),
                name,
                None,
                cast(Form, value["form"]),
                schema,
                value.get("media_type"),
                bool(value.get("required", True)),
                value.get("max_bytes"),
                (),
                {},
                (),
                (),
                {"form": "built_in"},
            )
        return promises


CALL = CallFragment(
    OWNER,
    "kind:call",
    {
        "properties": {
            "workflow": {
                "type": "string",
                "pattern": r"^workflow:[a-z0-9][a-z0-9_-]*@[0-9][0-9a-z.]*$",
            }
        },
        "required": ["workflow"],
    },
    callee="workflow",
)


class CallInterface:
    name = "call_interface"
    owner = OWNER
    phase: ClassVar[Literal["compile"]] = "compile"
    codes = (CALL_INTERFACE.code,)

    def lookup_keys(self, document: Mapping[str, object], world: CompileWorld) -> Sequence[str]:
        return ()

    def run(self, graph: ResolvedGraph, world: CompileWorld) -> Sequence[DraftFinding]:
        findings = []
        for stage in graph.stages.values():
            if stage.decl.kind != "call" or not stage.whole:
                continue
            item = find_item(world, Ref(str(stage.decl.kind_fields["workflow"])))
            if item is None:
                continue
            body = item.body

            def invalid(
                reason: str, field: str, message: str, where: str = stage.where
            ) -> DraftFinding:
                return DraftFinding(
                    CALL_INTERFACE.code,
                    reason,
                    join(where, field),
                    message,
                    CALL_INTERFACE.meaning,
                    Remedy(CALL_INTERFACE.what_to_change),
                )

            if not all(
                body.get(k)
                for k in (
                    "manifest_hash",
                    "lock_hash",
                    "compile_product_hash",
                    "configuration_run_id",
                    "graph_hash",
                )
            ):
                findings.append(
                    invalid("publication", "workflow", "The item lacks its sealed publication.")
                )
                continue
            declared = body.get("inputs")
            ports = (
                {p["name"]: p for p in declared if isinstance(p, dict)}
                if isinstance(declared, list)
                else {}
            )
            names = {n.binding for n in stage.needs}
            for name in sorted(
                ({k for k, p in ports.items() if p.get("required", True)} - names)
                | (names - set(ports))
            ):
                findings.append(
                    invalid(
                        "input",
                        "inputs",
                        f"The binding set does not match the published input {name}.",
                    )
                )
            for need in stage.needs:
                if need.binding not in ports:
                    continue
                port = ports[need.binding]
                if any(s.promise and s.promise.form != port["form"] for s in need.sources):
                    findings.append(
                        invalid(
                            "type", "inputs", f"Binding {need.binding} has an incompatible form."
                        )
                    )
        return findings
