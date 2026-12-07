"""Work-process collaborators for a step-two provider session."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import cast

from jsonpointer import JsonPointerException, resolve_pointer
from jsonschema import Draft202012Validator

from mission_control.application.engine.unit_services import UnitServices
from mission_control.application.ports.provider_port import BoundaryState, KeeperAsk, SubmitAnswer
from mission_control.domain.agents.agent_configuration import WorkerConfiguration
from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.engine.compiler.findings import Refusal, Remedy, make_fingerprint
from mission_control.domain.engine.compiler.manifest_types import JsonPointer
from mission_control.domain.engine.expressions import FactType
from mission_control.domain.engine.unit_wire import UnitGate, UnitRef
from mission_control.domain.json_value import JsonValue
from mission_control.domain.record.entry_types import EntryKey


def gate_gone(gate: UnitGate) -> bool:
    return (
        not gate.found
        or gate.run_status not in ("active", "paused")
        or not gate.current
        or bool(gate.settled)
    )


class GateMailbox:
    def __init__(self, units: UnitServices, unit: UnitRef) -> None:
        self.units = units
        self.unit = unit

    async def at_boundary(self) -> BoundaryState:
        gate = await self.units.read_gate(self.unit)
        if gate_gone(gate):
            return BoundaryState("gone", ())
        if gate.run_status == "paused" or gate.unit_status == "paused":
            return BoundaryState("paused", ())
        return BoundaryState("active", ())


class UnmeteredBudget:
    async def settle(self, model_call: EntryKey, usage: Mapping[str, int]) -> str | None:
        return None


class FixedWindowKeeper:
    def __init__(self) -> None:
        self.occupancy: Mapping[str, int] = {}

    async def after_call(self, usage: Mapping[str, int]) -> KeeperAsk | None:
        self.occupancy = dict(usage)
        return None

    async def cut(self, messages: Sequence[Mapping[str, JsonValue]]) -> str:
        raise RuntimeError("fixed keeper does not request a cut")

    async def summarize(self, messages: Sequence[Mapping[str, JsonValue]]) -> str:
        raise RuntimeError("fixed keeper does not request a summary")


class NoReleaseRead:
    async def release_of(self, unit: UnitRef, wait_id: str) -> str | None:
        return None

    async def decision(self, unit: UnitRef, release_id: str) -> Mapping[str, JsonValue]:
        raise RuntimeError("no release decisions exist at step two")


def _matches(value: JsonValue, kind: FactType) -> bool:
    match kind:
        case "boolean":
            return isinstance(value, bool)
        case "integer":
            return isinstance(value, int) and not isinstance(value, bool)
        case "number":
            return isinstance(value, (int, float)) and not isinstance(value, bool)
        case "string":
            return isinstance(value, str)
        case "list_of_string":
            return isinstance(value, list) and all(isinstance(item, str) for item in value)


class EntrySubmitDesk:
    def __init__(self, config: WorkerConfiguration, submitted: set[str]) -> None:
        self.contracts = {output.name: output for output in config.outputs if not output.standard}
        self.submitted = set(submitted)

    def owed(self) -> tuple[str, ...]:
        return tuple(
            sorted(
                name
                for name, row in self.contracts.items()
                if row.required and name not in self.submitted
            )
        )

    async def submit(
        self,
        call_id: str,
        output: str,
        hash: Hash,  # noqa: A002 -- provider port argument
        size: int,
        stated: Mapping[str, JsonValue],
        data: bytes,
    ) -> SubmitAnswer:
        errors: list[Refusal] = []
        facts: dict[str, JsonValue] = {}

        def refuse(where: str, reason: str, message: str) -> None:
            code = "OUTPUT_INVALID"
            errors.append(
                Refusal(
                    code,
                    reason,
                    JsonPointer(where),
                    output,
                    message,
                    True,
                    Remedy(message),
                    "06#s5-submit",
                    "fixable",
                    make_fingerprint(code, reason, where, hash),
                )
            )

        contract = self.contracts.get(output)
        if contract is None:
            refuse("/output", "undeclared", "Choose a declared output.")
            return SubmitAnswer("refused", {}, tuple(errors))
        value: JsonValue = None
        if contract.form == "structured":
            try:
                value = json.loads(data)
            except (ValueError, UnicodeDecodeError):
                refuse("/value", "form", "Submit a JSON value.")
            else:
                if contract.schema is not None:
                    for error in Draft202012Validator(
                        cast(dict[str, object], contract.schema.document)
                    ).iter_errors(value):
                        refuse("/value", str(error.validator), error.message)
        elif contract.form == "text":
            try:
                value = data.decode("utf-8")
                if not value:
                    raise ValueError("empty text")
            except ValueError:
                refuse("/value", "form", "Submit nonempty UTF-8 text.")
        for fact in contract.facts:
            try:
                found = resolve_pointer(value, fact.pointer)
            except JsonPointerException:
                found = None
            if _matches(found, fact.type):
                facts[fact.name] = found
            else:
                refuse(
                    fact.pointer, "fact", f"Provide {fact.name} as {fact.type} at {fact.pointer}."
                )
        if errors:
            return SubmitAnswer("refused", {}, tuple(errors))
        self.submitted.add(output)
        return SubmitAnswer("recorded", facts, ())
