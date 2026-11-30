"""The one runner of the Contract resolver's table of cases (specification 03, section 18.4).

Each case is one file of `cases/`, named for the behaviour it earns, with its `call`, what is given
to the resolver (7.2), and then what is expected. The runner never computes an expected value: it
builds the 7.6 types from the case, calls `ContractResolver`, and compares what it saw with the
expected value. Each case is one input, and every result is compared whole.

- `resolve_outputs`: `stage` (a stage as written in a manifest: `key`, `kind`, `outputs`),
  `at` (`address`, `where`, `skip`), `transfer` (the transfer profile, or null) and `items`
  (catalog items by the ref as written; `state`, `admitted`, `runnable` and `granted` default to
  an active, admitted, runnable and granted item, as in a seed file).
- `resolve_inputs`: `inputs` (workflow inputs as written), `transfer` and `items`.
  Both expect `outputs`, every resolved contract by name with all its fields (`schema` as its
  ref, `checks` as their refs), and `findings` (each `code`, `reason`, `where`).
- `lower_schema`: `schema` (`ref`, `hash`, `document`) and `subset` (`provider`, `keywords`). It
  expects `provider`, `source`, `document` and `dropped`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.tables.compiler.test_compiler_table import read_yaml

from mission_control.domain.engine.compiler.compile_types import (
    Address,
    CatalogItem,
    ProviderSchemaSubset,
    ResolvedOutputContract,
    ResolvedOutputs,
    Schema,
    StageAt,
    TransferProfile,
)
from mission_control.domain.engine.compiler.contracts.contract_resolver import ContractResolver
from mission_control.domain.engine.compiler.manifest_types import (
    CheckUse,
    DeclaredFact,
    OutputContract,
    StageDecl,
    WorkflowInput,
)

CASES = Path(__file__).resolve().parent / "cases"
RESOLVER = ContractResolver()
EXPECTED = ("outputs", "findings", "provider", "source", "document", "dropped")

Case = dict[str, Any]


def list_cases() -> list[Any]:
    found = []
    for path in sorted(CASES.glob("*.yaml")):
        case = read_yaml(path.read_bytes())
        found.append(pytest.param(case, id=f"{case['call']}:{path.stem}"))
    return found


# --- What is given, as the 7.6 types ---------------------------------------------------------


def make_output(written: dict[str, Any]) -> OutputContract:
    fields = dict(written)
    if fields.get("checks") is not None:
        fields["checks"] = tuple(CheckUse(**check) for check in fields["checks"])
    if fields.get("facts") is not None:
        fields["facts"] = tuple(DeclaredFact(**fact) for fact in fields["facts"])
    if fields.get("requires") is not None:
        fields["requires"] = tuple(fields["requires"])
    return OutputContract(**fields)


def make_stage(written: dict[str, Any]) -> StageDecl:
    outputs = tuple(make_output(output) for output in written.get("outputs") or ())
    return StageDecl(key=written["key"], kind=written["kind"], outputs=outputs)


def make_items(written: dict[str, Any] | None) -> dict[Any, CatalogItem]:
    items = {}
    for ref, item in (written or {}).items():
        items[ref] = CatalogItem(
            ref=item.get("ref", ref),
            hash=item["hash"],
            state=item.get("state", "active"),
            admitted=item.get("admitted", True),
            runnable=item.get("runnable", True),
            granted=item.get("granted", True),
            body=item.get("body") or {},
        )
    return items


def make_transfer(written: dict[str, Any] | None) -> TransferProfile | None:
    return None if written is None else TransferProfile(**written)


# --- What is seen, in the case's terms --------------------------------------------------------


def describe_contract(contract: ResolvedOutputContract) -> dict[str, Any]:
    return {
        "stage": contract.stage,
        "profile": contract.profile,
        "form": contract.form,
        "schema": None if contract.schema is None else contract.schema.ref,
        "media_type": contract.media_type,
        "required": contract.required,
        "max_bytes": contract.max_bytes,
        "checks": [check.use for check in contract.checks],
        "facts": [
            {"name": fact.name, "pointer": fact.pointer, "type": fact.type}
            for fact in contract.facts
        ],
        "digest": dict(contract.digest),
        "requires": [dict(entry) for entry in contract.requires],
        "set_by": dict(contract.set_by),
        "standard": contract.standard,
    }


def describe_resolved(resolved: ResolvedOutputs) -> dict[str, Any]:
    return {
        "outputs": {name: describe_contract(c) for name, c in resolved.outputs.items()},
        "findings": [
            {"code": f.code, "reason": f.reason, "where": f.where} for f in resolved.findings
        ],
    }


def run_resolve_outputs(case: Case) -> dict[str, Any]:
    at = case["at"]
    resolved = RESOLVER.resolve_outputs(
        make_stage(case["stage"]),
        StageAt(Address(at["address"]), at["where"], frozenset(at.get("skip") or ())),
        make_transfer(case.get("transfer")),
        make_items(case.get("items")),
    )
    return describe_resolved(resolved)


def run_resolve_inputs(case: Case) -> dict[str, Any]:
    inputs = [WorkflowInput(**written) for written in case["inputs"]]
    resolved = RESOLVER.resolve_inputs(
        inputs, make_transfer(case.get("transfer")), make_items(case.get("items"))
    )
    return describe_resolved(resolved)


def run_lower_schema(case: Case) -> dict[str, Any]:
    subset = case["subset"]
    lowered = RESOLVER.lower_schema(
        Schema(**case["schema"]),
        ProviderSchemaSubset(subset["provider"], frozenset(subset["keywords"])),
    )
    return {
        "provider": lowered.provider,
        "source": lowered.source,
        "document": lowered.document,
        "dropped": list(lowered.dropped),
    }


RUNNERS = {
    "resolve_outputs": run_resolve_outputs,
    "resolve_inputs": run_resolve_inputs,
    "lower_schema": run_lower_schema,
}


@pytest.mark.parametrize("case", list_cases())
def test_case(case: Case) -> None:
    seen = RUNNERS[case["call"]](case)
    expected = {key: case[key] for key in EXPECTED if key in case}
    assert {key: seen.get(key) for key in expected} == expected
