"""The one runner of the Surface generator's table of cases (specification 01, section 18.4).

Each case is one file of `cases/`, named for the behaviour it earns, with a `group`, what is given,
and what is expected. The runner builds what the case gives and compares; it never computes an
expected value.

What a case gives:

- `entries`: the snapshot's entries, each an `EntryFacts` as `registry.json` publishes it (5.6),
  of which a case writes what it needs: `name`, `mode`, `principals`, `surfaces`, `group`, and where
  they matter `personOnly`, `request_schema`, `summary`, `document_field`, `local`, `title`,
  `description`, `effect`, `field_notes`. The rest are fixed (`features` `[mc.observe-explain]`,
  `owner` `table`, an empty reply schema, the summary the name, the title the name, the
  description the summary, the effect `reads` for a read and `writes` for an act, no field notes,
  a contract hash of zeros). Or `tools`, a list of `{count, group, summary_length, fields, prefix,
  principals}`: `count` reads (of the kinds `person` and `agent` unless `principals` names others)
  on `api` and `mcp`, named `<prefix>_<n>` (the prefix is the group when not given), each with a
  summary of `summary_length` letters `x` and `fields` optional string fields `field_<n>` (none
  when not given), each noted `note`.
- `profiles`: the snapshot's agent tool profiles, each a list of operation names, or `all` for
  the name of every entry; none when not given.
- `codes`: `edge` for the ten `CodeFacts` of the edge (`edge_code_facts`), with `extra_codes`,
  each `{code, kind}`, made by `code_facts` with no status or exit.
- A refusal is `{code, kind}`, with `reason` where it matters; its other fields are fixed.

The groups:

- `parity`: `entries`; then `routes`, `mcp_tools` (by kind), `cli_commands` and `skill_entries`,
  each exactly.
- `mcp_tools`: `entries` and `kind`; then `tools`, the names in order.
- `ceilings`: `entries` or `tools`, and `profiles`; then `findings`, each `{profile, code,
  measured, limit}`, counted with `approximate_tokens`, and `measures` when given, each
  `{profile, tools, tokens}`. Or `text`, then `tokens`, for `approximate_tokens` itself.
- `tool_items`: `entries` and `kind`; then `items`, the `tools/list` items exactly.
- `to_wire`: `codes` and `refusals`; then `status`, `exit` and `retry_after_seconds`.
- `envelope`: `request_id` with `reply` (a JSON object) or `refusals`; then `envelope`.
"""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest
import yaml

from mission_control.application.edge.edge_codes import edge_code_facts
from mission_control.domain.surface.edge_types import (
    DispatchResult,
    EntryFacts,
    Hash,
    Refusal,
    RegistrySnapshot,
    Remedy,
)
from mission_control.domain.surface.operation_registry import code_facts
from mission_control.domain.surface.surface_generator import (
    approximate_tokens,
    check_ceilings,
    cli_commands,
    envelope,
    mcp_tools,
    profile_measures,
    routes,
    skill_entries,
    to_wire,
    tool_list_items,
)

CASES = Path(__file__).resolve().parent / "cases"
Case = dict[str, Any]
ZERO = Hash("sha256:" + "0" * 64)
EMPTY_SCHEMA = {"type": "object", "properties": {}, "required": [], "additionalProperties": False}


def build_facts(item: dict[str, Any]) -> EntryFacts:
    summary = item.get("summary", item["name"])
    return EntryFacts(
        name=item["name"],
        mode=item["mode"],
        principals=tuple(sorted(item["principals"])),
        person_only=item.get("personOnly", False),
        features=("mc.observe-explain",),
        owner="table",
        request_schema=item.get("request_schema", EMPTY_SCHEMA),
        reply_schema=EMPTY_SCHEMA,
        summary=summary,
        group=item.get("group"),
        surfaces=tuple(sorted(item["surfaces"])),
        document_field=item.get("document_field"),
        local=item.get("local", False),
        contract_hash=ZERO,
        title=item.get("title", item["name"]),
        description=item.get("description", summary),
        effect=item.get("effect", "reads" if item["mode"] == "read" else "writes"),
        field_notes=item.get("field_notes", {}),
    )


def build_tools(groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    entries = []
    for spec in groups:
        fields = [f"field_{number:02d}" for number in range(1, spec.get("fields", 0) + 1)]
        schema = {
            "type": "object",
            "properties": {name: {"type": "string"} for name in fields},
            "required": [],
            "additionalProperties": False,
        }
        for number in range(1, spec["count"] + 1):
            entries.append(
                {
                    "name": f"{spec.get('prefix', spec['group'])}_{number:02d}",
                    "mode": "read",
                    "principals": spec.get("principals", ["person", "agent"]),
                    "surfaces": ["api", "mcp"],
                    "group": spec["group"],
                    "summary": "x" * spec["summary_length"],
                    "request_schema": schema,
                    "field_notes": dict.fromkeys(fields, "note"),
                }
            )
    return entries


def build_snapshot(case: Case) -> RegistrySnapshot:
    items = case.get("entries") or build_tools(case.get("tools", []))
    codes = list(edge_code_facts()) if case.get("codes") == "edge" else []
    for extra in case.get("extra_codes", []):
        codes.append(code_facts(extra["code"], "table", extra["kind"], False, "m.", "r."))
    profiles = {
        name: tuple(item["name"] for item in items) if held == "all" else tuple(held)
        for name, held in case.get("profiles", {}).items()
    }
    return RegistrySnapshot(
        release="dev",
        entries={item["name"]: build_facts(item) for item in items},
        codes={facts.code: facts for facts in codes},
        registry_hash=ZERO,
        profiles=profiles,
    )


def build_refusal(item: dict[str, Any]) -> Refusal:
    return Refusal(
        code=item["code"],
        reason=item.get("reason"),
        where="",
        what=item.get("what", "table: what"),
        why=item.get("why", "why"),
        retry_safe=item.get("retry_safe", False),
        remedy=Remedy(text=item.get("remedy", "remedy")),
        see=f"refusal:{item['code']}",
        kind=item["kind"],
        fingerprint=Hash(item.get("fingerprint", ZERO)),
        detail_ref=None,
    )


def as_data(items: Any) -> Any:
    return [{key: _plain(value) for key, value in asdict(item).items()} for item in items]


def _plain(value: Any) -> Any:
    if isinstance(value, tuple):
        return [_plain(item) for item in value]
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    return value


def run_parity(case: Case) -> None:
    snapshot = build_snapshot(case)
    assert as_data(routes(snapshot)) == case["routes"]
    for kind, expected in case["mcp_tools"].items():
        assert as_data(mcp_tools(snapshot, kind)) == expected, kind
    assert as_data(cli_commands(snapshot)) == case["cli_commands"]
    assert as_data(skill_entries(snapshot)) == case["skill_entries"]


def run_mcp_tools(case: Case) -> None:
    tools = mcp_tools(build_snapshot(case), case["kind"])
    assert [tool.name for tool in tools] == case["tools"]


def run_tool_items(case: Case) -> None:
    items = tool_list_items(mcp_tools(build_snapshot(case), case["kind"]))
    assert items == case["items"]


def run_ceilings(case: Case) -> None:
    if "text" in case:
        assert approximate_tokens(case["text"]) == case["tokens"]
        return
    snapshot = build_snapshot(case)
    assert as_data(check_ceilings(snapshot, approximate_tokens)) == case["findings"]
    if "measures" in case:
        assert as_data(profile_measures(snapshot, approximate_tokens)) == case["measures"]


def run_to_wire(case: Case) -> None:
    wire = to_wire(tuple(build_refusal(r) for r in case["refusals"]), build_snapshot(case))
    assert (wire.status, wire.exit, wire.retry_after_seconds) == (
        case["status"],
        case["exit"],
        case["retry_after_seconds"],
    )


def run_envelope(case: Case) -> None:
    refusals = tuple(build_refusal(r) for r in case.get("refusals", []))
    result = DispatchResult(case["request_id"], case.get("reply"), refusals)
    assert envelope(result) == case["envelope"]


RUNNERS = {
    "parity": run_parity,
    "mcp_tools": run_mcp_tools,
    "tool_items": run_tool_items,
    "ceilings": run_ceilings,
    "to_wire": run_to_wire,
    "envelope": run_envelope,
}


def list_cases() -> list[Any]:
    found = []
    for path in sorted(CASES.glob("*.yaml")):
        case = yaml.safe_load(path.read_text(encoding="utf-8"))
        found.append(pytest.param(case, id=f"{case['group']}:{path.stem}"))
    return found


@pytest.mark.parametrize("case", list_cases())
def test_surface_generator_table(case: Case) -> None:
    RUNNERS[case["group"]](case)
