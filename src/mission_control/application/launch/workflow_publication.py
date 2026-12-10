"""Publish the immutable callable interface of an approved launch (chapter 12 §6)."""

import json
import re
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from mission_control.application.catalog.catalog_errors import catalog_refusal
from mission_control.application.edge.edge_codes import request_invalid
from mission_control.application.launch.launch_refusals import launch_refusal
from mission_control.application.launch.launch_rows import scope_of
from mission_control.application.ports.catalog_port import CatalogRefused
from mission_control.domain.catalog.catalog_items import ItemRefused, parse_ref
from mission_control.domain.catalog.workflow_outline import outline
from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.engine.compiler.findings import Refusal
from mission_control.domain.engine.compiler.yaml_document import ParsedDocument, read_document
from mission_control.domain.launch import launch_types as t
from mission_control.domain.launch.run_configuration import decode_configuration
from mission_control.domain.surface.edge_types import CallContext, JsonValue

if TYPE_CHECKING:
    from mission_control.application.launch.launch_gate import LaunchGate


async def publish(
    gate: "LaunchGate", call: CallContext, req: t.PublishWorkflowRequest
) -> t.PublishedWorkflow | Refusal:
    ref = parse_ref(req.ref)
    if ref is None or ref.kind != "workflow" or ref.moving:
        return request_invalid(
            "publish_workflow", "wrong_type", field="ref", expected="an exact workflow ref"
        )
    view = await gate.rows.launch_view(scope_of(call), req.run_id)
    # An approved launch (12 §6): the person's approval of this exact configuration, whether or
    # not the run has started since. Publishing starts nothing, so a workflow can be published,
    # and found, before anyone pays for a run of it (2026-12-09, for the workflow seed).
    if (
        not view
        or not (view.decision_id or view.approval_state == "approved")
        or view.approval_hash != req.configuration_hash
        or view.configuration_hash != req.configuration_hash
    ):
        return launch_refusal(
            gate.registries,
            "RUN_NOT_PENDING",
            "unknown",
            {"run_id": req.run_id},
            operation="publish_workflow",
        )
    config = decode_configuration(await gate.blobs.get(call.tenant, view.document_hash))
    stable = config.stable
    product = json.loads(await gate.blobs.get(call.tenant, stable.compile_product_hash))
    graph = product["graph"]
    if graph["workflow_key"] != ref.item:
        return request_invalid(
            "publish_workflow",
            "wrong_type",
            field="ref",
            expected="the approved workflow's name and an exact version",
        )

    def port(name: str, contract: dict[str, Any]) -> dict[str, JsonValue]:
        result = {
            key: contract[key]
            for key in ("form", "required", "media_type", "max_bytes")
            if contract.get(key) is not None
        }
        if contract.get("schema"):
            result["schema"] = contract["schema"]["ref"]
        return {"name": name, **result}

    inputs: list[JsonValue] = [
        port(name, c) for name, c in product["resolved"]["inputs"]["outputs"].items()
    ]
    exports: list[JsonValue] = []
    for e in graph.get("exports", []):
        source = graph["stages"][e["source"]]
        contract = next(c for c in source["outputs"] if c["name"] == e["output"])
        exports.append(
            port(e["name"], contract)
            | {"from": f"{e['source']}.{e['output']}", "required": e["required"]}
        )
    body: dict[str, JsonValue] = {
        "configuration_run_id": str(req.run_id),
        "configuration_hash": view.configuration_hash,
        "configuration_document_hash": view.document_hash,
        "workflow_id": str(view.workflow_id),
        "manifest_hash": stable.manifest_hash,
        "lock_hash": stable.lock_hash,
        "graph_hash": stable.graph_hash,
        "compile_product_hash": stable.compile_product_hash,
        "inputs": inputs,
        "exports": exports,
        "calls": sorted(
            {s["kind_fields"]["workflow"] for s in graph["stages"].values() if s["kind"] == "call"}
        ),
        # For search (21, owner 2026-12-09): what each stage is, and the publisher's examples.
        "title": ref.item,
        "stages": [_stage_summary(key, stage) for key, stage in sorted(graph["stages"].items())],
    }
    if req.manifest is not None:
        raw = req.manifest.encode("utf-8")
        parsed = read_document(raw)
        if hash_bytes(raw) != stable.manifest_hash or not isinstance(parsed, ParsedDocument):
            return request_invalid(
                "publish_workflow",
                "wrong_type",
                field="manifest",
                expected="the approved run's manifest, byte for byte (its manifest_hash)",
            )
        shown = outline(parsed.value)
        body["manifest"] = req.manifest
        body["patterns"] = shown["patterns"]
        body["stages"] = shown["stages"]
    if req.description:
        body["description"] = req.description[:2000]
    if req.examples:
        examples = _examples(req.examples)
        if examples is None:
            return request_invalid(
                "publish_workflow",
                "wrong_type",
                field="examples",
                expected="at most 20 examples, each a name, a description and inputs",
            )
        body["examples"] = examples
    try:
        row = await gate.catalog.put_published_workflow(call, req.ref, body)
    except (ItemRefused, CatalogRefused) as exc:
        return catalog_refusal(exc)
    return t.PublishedWorkflow(str(row.ref), row.hash, row.generation, row.created)


def _stage_summary(key: str, stage: Mapping[str, Any]) -> dict[str, JsonValue]:
    fields = stage.get("kind_fields") if isinstance(stage.get("kind_fields"), Mapping) else {}
    instruction = fields.get("instruction") if isinstance(fields, Mapping) else None
    first = (
        next((line.strip() for line in instruction.splitlines() if line.strip()), "")
        if isinstance(instruction, str)
        else ""
    )
    listed = stage.get("outputs")
    outputs: list[Any] = listed if isinstance(listed, list) else []
    return {
        "key": key,
        "kind": str(stage.get("kind", "")),
        "summary": first[:300],
        "outputs": [str(o["name"]) for o in outputs if isinstance(o, Mapping) and "name" in o],
    }


def _examples(examples: Sequence[Mapping[str, JsonValue]]) -> list[JsonValue] | None:
    """At most 20, each with a slug name, a description and an object of inputs."""
    if len(examples) > 20:
        return None
    out: list[JsonValue] = []
    for example in examples:
        name, inputs = example.get("name"), example.get("inputs", {})
        description = example.get("description", "")
        if (
            not isinstance(name, str)
            or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", name)
            or not isinstance(description, str)
            or len(description) > 2000
            or not isinstance(inputs, Mapping)
        ):
            return None
        row: dict[str, JsonValue] = {
            "name": name,
            "description": description,
            "inputs": dict(inputs),
        }
        if isinstance(title := example.get("title"), str):
            row["title"] = title[:300]
        out.append(row)
    return out
