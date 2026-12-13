"""Work-process collaborators for a step-two provider session."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import replace
from typing import Literal, Protocol, cast
from uuid import uuid4

from jsonpointer import JsonPointerException, resolve_pointer
from jsonschema import Draft202012Validator

from mission_control.application.engine.cited_handoff import CitedHandoffView
from mission_control.application.engine.unit_services import UnitServices
from mission_control.application.ports.provider_port import (
    BoundaryAddition,
    BoundaryState,
    KeeperAsk,
    ProviderRefused,
    SubmitAnswer,
)
from mission_control.domain.agents.agent_configuration import (
    ConfigOutput,
    HistoricalOutput,
    uses_row_schema,
)
from mission_control.domain.agents.candidate_contract import (
    candidate_checks_passed,
    candidate_errors,
)
from mission_control.domain.agents.submission_facts import submission_facts
from mission_control.domain.engine.canonical_json import Hash, write_canonical
from mission_control.domain.engine.compiler.findings import Refusal, Remedy, make_fingerprint
from mission_control.domain.engine.compiler.manifest_types import JsonPointer
from mission_control.domain.engine.expressions import FactType
from mission_control.domain.engine.review_assessment import check_assessment
from mission_control.domain.engine.unit_wire import UnitGate, UnitRef
from mission_control.domain.json_value import JsonValue
from mission_control.domain.record.entry_kinds import FACTS_LIMIT
from mission_control.domain.record.entry_types import EntryKey


def gate_gone(gate: UnitGate) -> bool:
    return (
        not gate.found
        or gate.run_status not in ("active", "paused")
        or not gate.current
        or bool(gate.settled)
    )


class GateMailbox:
    def __init__(
        self, units: UnitServices, unit: UnitRef, session: int = 1, driver: tuple[int, int] = (0, 1)
    ) -> None:
        self.session = session
        self.driver = driver
        self.claimant = uuid4()
        self.units = units
        self.unit = unit
        self.gate_unit = unit

    @classmethod
    def for_child(
        cls,
        units: UnitServices,
        parent: UnitRef,
        session: int,
        name: str,
        generation: int,
        driver: tuple[int, int],
    ) -> GateMailbox:
        address = f"{parent.address}/attempt:{parent.attempt}/session:{session}/sub:{name}"
        mailbox = cls(units, replace(parent, address=address), generation, driver)
        mailbox.gate_unit = parent
        return mailbox

    async def at_boundary(
        self, boundary: str = "", known: list[str] | None = None
    ) -> BoundaryState:
        gate = await self.units.read_gate(self.gate_unit)
        if gate_gone(gate):
            return BoundaryState("gone", ())
        if gate.run_status == "paused":
            return BoundaryState("paused", ())
        additions: list[BoundaryAddition] = []
        for _ in range(16):
            page = await self.units.claim_commands(
                self.unit,
                self.session,
                self.claimant,
                self.driver,
                [*(known or ()), *(a.received for a in additions)],
            )
            if not isinstance(page, list):
                raise ProviderRefused("CONFIGURATION_CHANGED", "command_claim")
            for cmd in page:
                if not isinstance(cmd, dict) or not isinstance(cmd.get("payload"), dict):
                    raise ValueError("Invalid command mailbox row")
                if cmd["state"] != "applied":
                    result = await self.units.mark_command_applied(
                        self.unit, self.session, int(str(cmd["received"])), self.claimant, boundary
                    )
                    if isinstance(result, dict) and result.get("state") in {
                        "revoked",
                        "stale",
                        "stopped",
                        "unsupported_target",
                    }:
                        continue
                    if not isinstance(result, dict) or result.get("state") != "applied":
                        raise ProviderRefused("CONFIGURATION_CHANGED", "command_disposition")
                payload = cast(dict[str, JsonValue], cmd["payload"])
                files = cast(list[dict[str, str]], payload.get("attachments", []))
                additions.append(
                    BoundaryAddition(
                        str(cmd["actor"]),
                        str(payload.get("message", "")),
                        str(cmd["digest"]),
                        tuple((item["ref"], item["hash"]) for item in files),
                        str(cmd["received"]),
                        cast(Literal["agent", "person"], cmd["sender_kind"]),
                        str(cmd["kind"]),
                    )
                )
            if len(page) < 16:
                return BoundaryState("active", tuple(additions))
        raise ProviderRefused("CONFIGURATION_CHANGED", "command_page_limit")


class UnmeteredBudget:
    async def settle(self, model_call: EntryKey, usage: Mapping[str, int]) -> str | None:
        return None


class FixedWindowKeeper:
    def __init__(self) -> None:
        self.occupancy: Mapping[str, int] = {}

    def observe(self, first: bool, count: int, owed: Sequence[str], checklist: JsonValue) -> None:
        pass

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


class OutputContracts(Protocol):
    @property
    def outputs(self) -> Sequence[ConfigOutput | HistoricalOutput]: ...


class EntrySubmitDesk:
    def __init__(
        self,
        config: OutputContracts,
        submitted: set[str],
        handoff: CitedHandoffView | None = None,
        receipt_reader: Callable[[str, int, str], Awaitable[Mapping[str, JsonValue] | None]]
        | None = None,
        judge: Mapping[str, JsonValue] | None = None,
        *,
        include_standard: bool = False,
        map_collections: tuple[str, ...] = (),
        fragment_check: Callable[[str, bytes], Awaitable[Sequence[Refusal]]] | None = None,
    ) -> None:
        self.receipt_reader = receipt_reader
        self.judge = judge
        self.handoff = handoff
        self.fragment_check = fragment_check
        self.map_collections = map_collections
        self.contracts = {
            output.name: output
            for output in config.outputs
            if include_standard or not output.standard
        }
        self.submitted = set(submitted)

    async def resolve_receipt(
        self, source: str, revision: int, target: str
    ) -> Mapping[str, JsonValue] | None:
        contract = self.contracts.get(source)
        registration = getattr(contract, "candidate_registration", None)
        if (
            not registration
            or source not in self.submitted
            or registration.get("target") != target
            or self.receipt_reader is None
        ):
            return None
        # The separate outbox worker may still be registering the just-committed revision.
        # Wait on the local observation only. Never repeat the effect or substitute another head.
        for delay in (0.0, 0.2, 0.4, 0.8, 1.6, 2.0):
            if delay:
                await asyncio.sleep(delay)
            observation = await self.receipt_reader(source, revision, target)
            if observation is not None:
                receipt = dict(observation)
                receipt["checks_passed"] = candidate_checks_passed(
                    receipt.get("registration_state"), receipt.pop("postconditions", None)
                )
                return receipt
        return None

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
        *,
        verified_form: str | None = None,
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
        limit = getattr(contract, "max_bytes", None)
        if limit is not None and size > limit:
            refuse("/value", "too_large", f"Submit at most {limit} bytes, received {size}.")
        if contract.form in ("structured", "collection") or (
            contract.form == "receipt" and verified_form == "receipt"
        ):
            try:
                value = json.loads(data)
            except (ValueError, UnicodeDecodeError):
                refuse("/value", "form", "Submit a JSON value.")
            else:
                if contract.form == "collection" and not isinstance(value, list):
                    refuse("/value", "form", "Submit an ordered array of rows.")
                elif contract.form == "receipt" and not isinstance(value, dict):
                    refuse("/value", "form", "A verified receipt must be a JSON object.")
                elif contract.schema is not None:
                    document = cast(dict[str, object], contract.schema.document)
                    validator = Draft202012Validator(document)
                    rows = (
                        ((f"/value/{index}", row) for index, row in enumerate(value))
                        if uses_row_schema(contract) and isinstance(value, list)
                        else iter((("/value", value),))
                    )
                    for prefix, row in rows:
                        for error in validator.iter_errors(row):
                            pointer = "".join(
                                "/" + str(part).replace("~", "~0").replace("/", "~1")
                                for part in error.absolute_path
                            )
                            refuse(prefix + pointer, str(error.validator), error.message)
        elif contract.form in ("receipt", "code_change") and verified_form != contract.form:
            refuse(
                "/value",
                "unverified_origin",
                f"Submit {contract.form} through its verified producer.",
            )
        elif contract.form == "text":
            try:
                value = data.decode("utf-8")
                if not value:
                    raise ValueError("empty text")
            except ValueError:
                refuse("/value", "form", "Submit nonempty UTF-8 text.")
        registration = getattr(contract, "candidate_registration", None)
        if registration:
            for where, reason, message in candidate_errors(registration, stated, data):
                refuse(where, reason, message)
        if self.handoff is not None and not self.handoff.valid(value):
            refuse(
                "/value",
                "citation",
                "Cite the exact sources and entries in the granted transcript view.",
            )
        if self.judge is not None:
            error = check_assessment(self.judge, stated, value)
            if error:
                refuse("/stated/assessment", "assessment", error)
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
        checks: list[Mapping[str, JsonValue]] = []
        for check in getattr(contract, "checks", ()):
            params = check["params"]
            field = params.get("field", "name") if isinstance(params, dict) else "name"
            check_rows = value.get("sdks") if isinstance(value, dict) else value
            valid = False
            if (
                check["runner"] == "checks.unique_keys"
                and isinstance(check_rows, list)
                and isinstance(field, str)
            ):
                keys = [
                    write_canonical(row[field])
                    for row in check_rows
                    if isinstance(row, dict) and field in row
                ]
                valid = len(set(keys)) == len(check_rows)
            result = {**check, "passed": valid}
            checks.append(result)
            if not valid and check["severity"] == "block":
                refuse(
                    "/value", "check", f"Correct the value for {check['ref']} ({check['runner']})."
                )
        if output in self.map_collections and isinstance(value, list):
            member_keys: set[str] = set()
            for i, member in enumerate(value):
                key = member.get("key") if isinstance(member, dict) else None
                if not isinstance(key, str) or not key or key in member_keys:
                    refuse(
                        f"/value/{i}/key",
                        "map_key",
                        "Each member needs a distinct nonempty string key.",
                    )
                    break
                member_keys.add(key)
        if self.fragment_check and not errors:
            errors.extend(await self.fragment_check(output, data))
        if not errors and isinstance(contract, (ConfigOutput, HistoricalOutput)):
            # Both SHA-256 digests have the same wire width. Refuse before changing
            # the owed set so the agent can correct oversized metadata in-place.
            record = submission_facts(contract, hash, stated, facts, checks)
            if len(write_canonical(record)) > FACTS_LIMIT:
                refuse(
                    "/stated",
                    "too_large",
                    "Shorten facts and stated metadata. Put prose in the output value.",
                )
        if errors:
            return SubmitAnswer("refused", {}, tuple(errors))
        self.submitted.add(output)
        return SubmitAnswer("recorded", facts, (), tuple(checks))
