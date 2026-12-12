"""Publish the immutable callable interface of an approved launch.

WorkflowHandlers supplies the request. WorkflowPublisher reads the recorded launch and its
sealed bytes, then writes the workflow definition through ItemStore.
"""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from mission_control.application.catalog.items import ItemStore
from mission_control.application.launch.launch_refusals import launch_refusal
from mission_control.application.launch.launch_rows import LaunchView, scope_of
from mission_control.application.ports.blob_custody_port import BlobStore
from mission_control.application.ports.launch_view_port import LaunchViewPort
from mission_control.application.refusals import RefusalFactory
from mission_control.application.workflow.workflow_surface import DESCRIPTION_CHARS
from mission_control.domain.catalog.catalog_items import ItemRefused, RefParts, parse_ref
from mission_control.domain.catalog.workflow_outline import outline
from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.engine.compiler.registry.compiler_registries import CompilerRegistries
from mission_control.domain.engine.compiler.yaml_document import ParsedDocument, read_document
from mission_control.domain.launch.launch_types import (
    PublishedWorkflow,
    PublishWorkflowRequest,
    StablePart,
)
from mission_control.domain.launch.run_configuration import decode_configuration
from mission_control.domain.surface.edge_types import CallContext, JsonValue, Refused

# Compile products are JSON documents read from custody.
type Product = Mapping[str, Any]

SUMMARY_CHARS = 300  # The preview shown by search.
# An example's name is a slug, as the catalog's item names are.
EXAMPLE_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")


@dataclass(frozen=True, kw_only=True)
class WorkflowPublisher:
    """Publish the callable interface of an approved run at an immutable catalog version.

    WorkflowHandlers calls this service. The launch view identifies the approval,
    custody supplies its compile product, and ItemStore records the published interface.
    """

    launch_views: LaunchViewPort
    blobs: BlobStore
    items: ItemStore
    registries: CompilerRegistries  # launch_refusal reads registered refusal facts.

    async def publish(
        self, call: CallContext, request: PublishWorkflowRequest
    ) -> PublishedWorkflow:
        """Read the approved configuration and publish its inputs, exports and search fields.

        Args:
            call: The verified caller and tenant.
            request: The approved run, configuration hash, exact workflow ref and search fields.

        Returns:
            The catalog ref, content hash, generation and whether this call created the item.

        Raises:
            Refused: The run, request or configuration does not match.
            ItemRefused: The ref names no item the catalog can hold, an example is badly formed,
                or the workflow definition is invalid.
            CatalogRefused: The catalog could not accept the requested version.
        """
        refusals = RefusalFactory(self.registries)
        ref = _exact_workflow_ref(request.ref)
        view = await self._approved_configuration(call, request)
        stable = decode_configuration(await self.blobs.get(call.tenant, view.document_hash)).stable
        product = json.loads(await self.blobs.get(call.tenant, stable.compile_product_hash))
        _require_approved_workflow(ref, product["graph"], refusals)
        body = _catalog_body(request, ref, view, stable, product, refusals)
        row = await self.items.put_published_workflow(call, request.ref, body)
        return PublishedWorkflow(
            ref=str(row.ref), hash=row.hash, generation=row.generation, created=row.created
        )

    async def _approved_configuration(
        self, call: CallContext, request: PublishWorkflowRequest
    ) -> LaunchView:
        view = await self.launch_views.launch_view(scope_of(call), request.run_id)
        # An approved launch (12 §6): the person's approval of this exact configuration, whether or
        # not the run has started since. Publishing starts nothing, so a workflow can be published,
        # and found, before anyone pays for a run of it (2026-12-09, for the workflow seed).
        if (
            not view
            or not (view.decision_id or view.approval_state == "approved")
            or view.approval_hash != request.configuration_hash
            or view.configuration_hash != request.configuration_hash
        ):
            raise Refused(
                launch_refusal(
                    self.registries,
                    "RUN_NOT_PENDING",
                    "unknown",
                    {"run_id": request.run_id},
                    operation=call.operation_name(),
                )
            )
        return view


def _exact_workflow_ref(value: str) -> RefParts:
    # The edge holds the ref to the exact-workflow-ref pattern. An item over MAX_ITEM_ID or a
    # version over MAX_VERSION still passes it, and parse_ref refuses those.
    ref = parse_ref(value)
    if ref is None:
        raise ItemRefused("ITEM_INVALID", "bad_ref", {"pointer": "/ref"})
    return ref


def _require_approved_workflow(ref: RefParts, graph: Product, refusals: RefusalFactory) -> None:
    approved = graph["workflow_key"]
    if approved != ref.item:
        raise Refused(
            refusals.make(
                "WORKFLOW_NAME_MISMATCH",
                where="/ref",
                why=(
                    f"The approved run is of the workflow `{approved}`; the ref names `{ref.item}`."
                ),
            )
        )


def _port_contract(name: str, contract: dict[str, Any]) -> dict[str, JsonValue]:
    result = {
        key: contract[key]
        for key in ("form", "required", "media_type", "max_bytes")
        if contract.get(key) is not None
    }
    if contract.get("schema"):
        result["schema"] = contract["schema"]["ref"]
    return {"name": name, **result}


def _callable_interface(product: Product) -> dict[str, JsonValue]:
    graph = product["graph"]
    inputs: list[JsonValue] = [
        _port_contract(name, contract)
        for name, contract in product["resolved"]["inputs"]["outputs"].items()
    ]
    exports: list[JsonValue] = []
    for export in graph.get("exports", []):
        source = graph["stages"][export["source"]]
        contract = next(c for c in source["outputs"] if c["name"] == export["output"])
        exports.append(
            _port_contract(export["name"], contract)
            | {"from": f"{export['source']}.{export['output']}", "required": export["required"]}
        )
    return {
        "inputs": inputs,
        "exports": exports,
        "calls": sorted(
            {s["kind_fields"]["workflow"] for s in graph["stages"].values() if s["kind"] == "call"}
        ),
    }


def _approved_run_fields(
    request: PublishWorkflowRequest, view: LaunchView, stable: StablePart
) -> dict[str, JsonValue]:
    return {
        "configuration_run_id": str(request.run_id),
        "configuration_hash": view.configuration_hash,
        "configuration_document_hash": view.document_hash,
        "workflow_id": str(view.workflow_id),
        "manifest_hash": stable.manifest_hash,
        "lock_hash": stable.lock_hash,
        "graph_hash": stable.graph_hash,
        "compile_product_hash": stable.compile_product_hash,
    }


def _catalog_body(
    request: PublishWorkflowRequest,
    ref: RefParts,
    view: LaunchView,
    stable: StablePart,
    product: Product,
    refusals: RefusalFactory,
) -> dict[str, JsonValue]:
    graph = product["graph"]
    body: dict[str, JsonValue] = {
        **_approved_run_fields(request, view, stable),
        **_callable_interface(product),
        # For search (21, owner 2026-12-09): what each stage is, and the publisher's examples.
        "title": ref.item,
        "stages": [_stage_summary(key, stage) for key, stage in sorted(graph["stages"].items())],
    }
    _attach_manifest(body, request, stable, refusals)
    if request.description:
        body["description"] = request.description  # the edge holds it to DESCRIPTION_CHARS
    _attach_examples(body, request)
    return body


def _attach_manifest(
    body: dict[str, JsonValue],
    request: PublishWorkflowRequest,
    stable: StablePart,
    refusals: RefusalFactory,
) -> None:
    if request.manifest is not None:
        raw = request.manifest.encode("utf-8")
        parsed = read_document(raw)
        sent = hash_bytes(raw)
        if sent != stable.manifest_hash or not isinstance(parsed, ParsedDocument):
            raise Refused(
                refusals.make(
                    "WORKFLOW_MANIFEST_MISMATCH",
                    where="/manifest",
                    why=(
                        f"The manifest sent hashes to `{sent}`; the approved run's manifest "
                        f"hashes to `{stable.manifest_hash}`."
                    ),
                )
            )
        shown = outline(parsed.value)
        body["manifest"] = request.manifest
        body["patterns"] = shown["patterns"]
        body["stages"] = shown["stages"]


def _attach_examples(body: dict[str, JsonValue], request: PublishWorkflowRequest) -> None:
    if request.examples:  # the edge holds their count to MAX_EXAMPLES
        body["examples"] = [
            _checked_example(index, item) for index, item in enumerate(request.examples)
        ]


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
        "summary": first[:SUMMARY_CHARS],
        "outputs": [str(o["name"]) for o in outputs if isinstance(o, Mapping) and "name" in o],
    }


def _example_refused(index: int, key: str, explain: str) -> ItemRefused:
    return ItemRefused(
        "ITEM_INVALID", "wrong_type", {"pointer": f"/examples/{index}/{key}", "explain": explain}
    )


def _checked_example(index: int, example: Mapping[str, JsonValue]) -> JsonValue:
    """One worked input as search stores it: a slug name, a description and an object of inputs.

    A rule on each list item, which a limit on the list cannot say: a domain rule, refused with
    the catalog's code for a request value.
    """
    name, inputs = example.get("name"), example.get("inputs", {})
    description = example.get("description", "")
    if not isinstance(name, str) or not EXAMPLE_NAME.fullmatch(name):
        raise _example_refused(index, "name", "An example's name is a slug of 1 to 64 characters.")
    if not isinstance(description, str) or len(description) > DESCRIPTION_CHARS:
        raise _example_refused(
            index,
            "description",
            f"An example's description is a text of at most {DESCRIPTION_CHARS:,} characters.",
        )
    if not isinstance(inputs, Mapping):
        raise _example_refused(index, "inputs", "An example's inputs are an object.")
    row: dict[str, JsonValue] = {"name": name, "description": description, "inputs": dict(inputs)}
    if isinstance(title := example.get("title"), str):
        row["title"] = title[:SUMMARY_CHARS]
    return row
