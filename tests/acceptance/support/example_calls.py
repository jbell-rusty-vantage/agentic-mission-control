"""Every operation's examples as calls on the running stack: the plan of the operation walk.

`tests/acceptance/operation_walks.py` sends each example through `missionctl` and through
`POST /mcp` (or, for an operation on neither, the API). This module says what it sends, and holds
no stack: the steps in the order their `after` (and the values they take) allow, who makes each
call, the command line and the tool arguments, which values come from earlier replies
(`BINDINGS`) and which the walk sends instead of an example's own (`WALK_VALUES`).

The command line and the tool arguments are built by `tools/dev/operation_pages.py`'s
`command_argv` and `tool_arguments`, the functions that write each example on its domain's page
(`docs/operations/<domain>.md`), so a page shows the call this walk proves.

Used by: tests/acceptance/operation_walks.py.
Spec: plan unit U21; SPEC §5 (the example rules), §10 (the same text on both surfaces).
"""

from __future__ import annotations

import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from mission_control.domain.surface.edge_types import JsonValue
from mission_control.domain.surface.materialize import BoundOperation, Operations
from mission_control.domain.surface.operation_spec import Example
from mission_control.domain.surface.rendered_reply import next_line_for
from mission_control.domain.surface.surface_generator import CommandSpec

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools" / "dev"))
from operation_pages import command_argv, tool_arguments  # noqa: E402 (tools/dev is no package)
from registry_snapshot import make_operations  # noqa: E402

Caller = Literal["agent", "person", "owner"]
# The agent tool profiles (application/domains.py `PROFILES`), narrowest first: an agent's step is
# made by the first that holds its operation.
PROFILE_ORDER = ("watcher", "composer", "operator")
# The run the walk launches: the scripted F0 manifest, at no model cost (U21 "Walk values").
F0 = "tests/tables/compiler/fixtures/manifests/f0.yaml"
F0_INPUTS: dict[str, JsonValue] = {"topic": "agent SDKs"}


# --------------------------------------------------------------------------- where values come from


@dataclass(frozen=True)
class From:
    """A value taken from an earlier step's reply: `source` is the operation, `path` the keys and
    list indexes into its reply (`-1` is the last item)."""

    source: str
    path: tuple[str | int, ...]

    def read(self, replies: Mapping[str, Any]) -> JsonValue:
        value: Any = replies[self.source]
        for key in self.path:
            value = value[key]
        return value


@dataclass(frozen=True)
class Made:
    """A value the walk makes for itself when it starts (`made_values`)."""

    name: str


@dataclass(frozen=True)
class Target:
    """A unit of the walk's run, as control's `target`: the example's target with the run's id and
    the first unit's address and attempt from `run_units`' reply."""


@dataclass(frozen=True)
class Source:
    """An entry and a position of the walk's run, as `control_fork_prepare`'s `source`: the unit of
    `run_units`' reply and the last entry of `run_entries`' reply."""


@dataclass(frozen=True)
class Sent:
    """What the walk sent an earlier step with: its `request_id`, or the `principal` that made it
    (a refused or unapplied act's reply may name neither)."""

    source: str
    what: Literal["request_id", "principal"]


@dataclass(frozen=True)
class Omit:
    """The example's field is left out of the walk's request."""


Value = From | Made | Target | Source | Sent | Omit

# A request field of an example that expects a reply takes its value from an earlier reply, by the
# field's name; `<operation>.<field>` binds one operation's field only (an `address` is a unit's in
# `run_output` and an entry's in `run_entry`). A probe that expects a refusal keeps its own values.
BINDINGS: dict[str, Value] = {
    "stamp": From("catalog_orient", ("stamp",)),
    "workflow_id": From("workflow_compose", ("check", "workflow_id")),
    "lock_hash": From("workflow_compose", ("check", "lock", "hash")),
    "run_id": From("launch_submit", ("run_id",)),
    "approval_id": From("launch_submit", ("approval_id",)),
    "configuration_hash": From("launch_submit", ("configuration_hash",)),
    "plan_hash": From("launch_submit", ("plan_hash",)),
    "renderer_version": From("launch_plan", ("renderer_version",)),
    "target": Target(),
    "control_fork_prepare.source": Source(),
    "sender": Sent("control_command", "principal"),
    "id": Sent("control_command", "request_id"),
    "run_entry.address": From("run_entries", ("entries", 0, "address")),
    "run_output.address": From("run_units", ("units", 0, "address")),
    "run_output.attempt": From("run_units", ("units", 0, "attempt")),
    "run_output_body.address": From("run_units", ("units", 0, "address")),
    "run_output_body.attempt": From("run_units", ("units", 0, "attempt")),
}


@dataclass(frozen=True)
class WalkValue:
    """What the walk sends instead of one example's own values, and why.

    `fields` replace the example's request fields (a `From` or `Made` is resolved when the step
    runs); `document` is a repository path sent instead of the example's document; `after` names
    the operations whose replies the step reads, beyond the example's own `after`; `expect` is the
    outcome the walk's call must have where the walk's situation is not the example's (the report
    shows both).
    """

    why: str
    fields: Mapping[str, JsonValue | Value] = field(default_factory=dict)
    document: str | None = None
    after: tuple[str, ...] = ()
    expect: str | None = None


# The controls the walk sends after its scripted run ended, by an agent that did not seal it. U21
# saw the receipts `unavailable` and `point_unavailable` (replies); since U23 each is a refusal,
# held to its code on both surfaces.
ENDED_RUN = "the walk's scripted run has ended, and the operator did not seal it: "
RECORD_GRANT_WHY = (
    "the watcher reads a run another agent sealed: the owner let it read the run's record"
)
# Keyed by (operation, example title). The walk changes nothing it did not make and costs nothing.
WALK_VALUES: dict[tuple[str, str], WalkValue] = {
    ("catalog_describe", "Read a skill"): WalkValue(
        "the example's skill is imported from Knowledge Services; every installation holds the "
        "seed model",
        {"ref": "model:default@1"},
    ),
    ("catalog_show", "Show the Tavily MCP server"): WalkValue(
        "a scripted stack holds no Tavily server; every installation holds the seed model",
        {"ref": "model:default@1"},
    ),
    ("catalog_put", "Put a hook"): WalkValue(
        "a fixed ref exists after the first walk (ITEM_VERSION_EXISTS for other content): the "
        "walk's own hook, its version from the clock",
        {"document": Made("hook_document")},
        # A put moves the catalog's stamp: the reads that carry orient's stamp go first.
        after=("catalog_describe",),
    ),
    ("catalog_admit", "Admit an imported skill"): WalkValue(
        "never admit a seed's or a person's item: the hook the walk just put",
        {"ref": From("catalog_put", ("ref",))},
        after=("catalog_put",),
    ),
    ("catalog_retire", "Retire an old profile"): WalkValue(
        "never retire a seed or a person's item: the hook the walk just put and admitted",
        {"ref": From("catalog_put", ("ref",))},
        after=("catalog_admit",),
    ),
    ("workflow_compose", "Compose the seed workflow delegate-call"): WalkValue(
        "delegate-call names a paid model and items the scripted seed lacks; F0's check is the "
        "one the walk launches",
        document=F0,
    ),
    ("workflow_fit", "Fit the stage `frame` of delegate-call"): WalkValue(
        "delegate-call's harness profile is not in the scripted seed (NAME_NOT_FOUND); F0's other "
        "stage",
        {"stage": "/workflow/stages/summarize"},
        document=F0,
    ),
    ("access_secret_put", "A value that is too short is refused at the edge"): WalkValue(
        "the local stack holds the real Tavily key (`./dev secrets push`)",
        {"name": "operation_walk_key"},
    ),
    ("access_secret_put", "A person who is not the tenant's owner is refused at the edge"): (
        WalkValue(
            "the local stack holds the real Tavily key (`./dev secrets push`)",
            {"name": "operation_walk_key", "value": "operation-walk-dummy-value"},
        )
    ),
    ("launch_submit", "Submit delegate-call"): WalkValue(
        "delegate-call runs a paid model; F0 runs the scripted one",
        {"inputs": F0_INPUTS},
        document=F0,
    ),
    ("workflow_publish", "Publish research-review v2"): WalkValue(
        "the walk publishes only what it approved: the F0 run's workflow, its version from the "
        "clock",
        {"ref": Made("workflow_ref")},
    ),
    ("access_request", "Ask the person to approve a launch"): WalkValue(
        "the act staged is the approval of the walk's own run, its fields from that run's seal",
        {
            "fields": {
                "approval_id": From("launch_submit", ("approval_id",)),
                "answer": "yes",
                "configuration_hash": From("launch_submit", ("configuration_hash",)),
                "plan_hash": From("launch_submit", ("plan_hash",)),
                "renderer_version": From("launch_plan", ("renderer_version",)),
            }
        },
    ),
    ("access_record_grant", "Let a watching agent read a run's record"): WalkValue(
        "the reader is the walk's watcher agent, which makes the run's reads",
        {"reader": Made("watcher_principal")},
    ),
    **{
        (name, title): WalkValue(RECORD_GRANT_WHY, after=("access_record_grant",))
        for name, title in (
            ("run_feed", "A first snapshot"),
            ("run_entries", "The first entries of a run"),
            ("run_entry", "Open the third entry of `frame`"),
        )
    },
    **{
        (name, title): WalkValue(
            RECORD_GRANT_WHY + "; the output is F0's first stage's (`scan` writes `sdks`), "
            "delegate-call's `write` writes `report`",
            {"output": "sdks"},
            after=("access_record_grant",),
        )
        for name, title in (
            ("run_output", "The first revision of `report`"),
            ("run_output_body", "The first 64 KB of `report`"),
        )
    },
    ("run_units", "The running units"): WalkValue(
        "the scripted run has ended when its reads are made (stable then), so no unit is running: "
        "every unit",
        {"status": Omit()},
    ),
    ("control_stop", "Stop a run"): WalkValue(
        "the walk does not race the engine: its scripted run has ended, and a stop of a run that "
        "is not active or paused is refused TARGET_UNAVAILABLE (U23; request_run_stop returns "
        "nothing for an absent, foreign or ended run alike); the last control the walk sends",
        after=("control_command", "control_add_context", "control_fork_prepare"),
        expect="TARGET_UNAVAILABLE",
    ),
    ("control_command", "Tell a unit to focus"): WalkValue(
        ENDED_RUN + "a command to it is refused TARGET_UNAVAILABLE",
        expect="TARGET_UNAVAILABLE",
    ),
    ("control_add_context", "Attach a short note"): WalkValue(
        ENDED_RUN + "a file for it is refused TARGET_UNAVAILABLE", expect="TARGET_UNAVAILABLE"
    ),
    ("control_command_show", "Was my command applied?"): WalkValue(
        ENDED_RUN + "the command the walk sent was refused, so none is stored: TARGET_UNAVAILABLE",
        after=("control_command",),
        expect="TARGET_UNAVAILABLE",
    ),
    ("control_fork_compare", "Compare two variants"): WalkValue(
        ENDED_RUN + "it has no fork lines to compare: TARGET_UNAVAILABLE",
        expect="TARGET_UNAVAILABLE",
    ),
    ("control_fork_prepare", "Fork one stage with a sharper instruction"): WalkValue(
        ENDED_RUN + "the example's point is not in its record: FORK_POINT_UNAVAILABLE",
        expect="FORK_POINT_UNAVAILABLE",
    ),
}


HOOK_BODY = '{"events": ["after_turn"], "action": "observe"}'  # the walk's hook observes only


def made_values(principals: Mapping[str, str], now: float | None = None) -> dict[str, JsonValue]:
    """The values the walk makes when it starts: refs whose version is the clock's second, so each
    walk writes new versions and never another's; and its agents' principals, by profile."""
    version = int(time.time() if now is None else now)
    hook = f"hook:operation-walk@{version}"
    return {
        "hook_ref": hook,
        "hook_document": f'ref: "{hook}"\nbody: {HOOK_BODY}\n',
        "workflow_ref": f"workflow:sdk-scan@{version}",
        **{f"{profile}_principal": principal for profile, principal in principals.items()},
    }


# ------------------------------------------------------------------------------------ the steps


@dataclass(frozen=True)
class WalkStep:
    """One example of one operation, as the walk sends it."""

    operation: BoundOperation
    example: Example
    caller: Caller
    surfaces: tuple[str, ...]  # ("cli", "mcp"), one of them, or ("api",)
    after: tuple[str, ...]  # every operation whose reply this step reads or must follow

    @property
    def name(self) -> str:
        return self.operation.spec.name

    @property
    def walk_value(self) -> WalkValue | None:
        return WALK_VALUES.get((self.name, self.example.title))

    @property
    def is_act(self) -> bool:
        return self.operation.spec.mode == "act"


def caller_of(operation: BoundOperation, example: Example) -> Caller:
    """Who makes an example's call: the example's own word, else the least privileged caller the
    operation allows."""
    spec = operation.spec
    if example.caller is not None:
        return example.caller
    if "owner" in spec.needs:
        return "owner"
    return "person" if spec.person_only or "agent" not in spec.callers else "agent"


def surfaces_of(operation: BoundOperation) -> tuple[str, ...]:
    """Where the walk sends an example: the command line and MCP when the operation is on them,
    else the API (an operation on neither is still called over HTTP)."""
    on = tuple(surface for surface in ("cli", "mcp") if surface in operation.spec.surfaces)
    return on or ("api",)


def binding_for(name: str, field_name: str) -> Value | None:
    """The binding of one request field: the operation's own first, then the field's."""
    return BINDINGS.get(f"{name}.{field_name}", BINDINGS.get(field_name))


def _sources(value: Value | JsonValue) -> set[str]:
    """The operations a value is read from (inside an object too)."""
    if isinstance(value, dict):
        return set().union(*(_sources(item) for item in value.values()))
    if isinstance(value, From | Sent):
        return {value.source}
    if isinstance(value, Target):
        return {"launch_submit", "run_units"}
    if isinstance(value, Source):
        return {"launch_submit", "run_units", "run_entries"}
    return set()


def step_after(operation: BoundOperation, example: Example) -> tuple[str, ...]:
    """Every operation a step must follow: its example's `after`, the sources of its bound fields
    and of its walk values, and the walk value's own `after`."""
    name = operation.spec.name
    after = set(example.after)
    walk_value = WALK_VALUES.get((name, example.title))
    if example.expect == "reply":
        for field_name in example.request:
            if (bound := binding_for(name, field_name)) is not None:
                after |= _sources(bound)
    if walk_value is not None:
        after |= set(walk_value.after)
        for value in walk_value.fields.values():
            after |= _sources(value)
    after.discard(name)
    return tuple(sorted(after))


def walk_steps(operations: Operations) -> list[WalkStep]:
    """Every example of every operation, each after the operations it follows (`step_after`), in the
    specs' order otherwise. Every operation is on the CLI, MCP or the API, so none is left out."""
    pending = [
        WalkStep(
            operation,
            example,
            caller_of(operation, example),
            surfaces_of(operation),
            step_after(operation, example),
        )
        for operation in operations.by_name.values()
        for example in operation.spec.examples
    ]
    left = {step.name: sum(1 for other in pending if other.name == step.name) for step in pending}
    ordered: list[WalkStep] = []
    while pending:
        # An operation is done when every example of it is: a probe of `launch_plan` that needs no
        # run does not let a step that reads `launch_plan`'s reply go first.
        ready = [step for step in pending if all(left.get(name, 0) == 0 for name in step.after)]
        if not ready:
            cycle = ", ".join(step.name for step in pending)
            raise ValueError(f"a cycle in the examples' after: {cycle}")
        ordered += ready
        pending = [step for step in pending if step not in ready]
        for step in ready:
            left[step.name] -= 1
    return ordered


def needs_run(step: WalkStep, steps: Sequence[WalkStep]) -> bool:
    """True for the steps of part B: `launch_submit` and every step that follows it."""
    if step.name == "launch_submit":
        return True
    follows: dict[str, set[str]] = {}
    for other in steps:
        if other.example.expect == "reply":
            follows.setdefault(other.name, set()).update(other.after)
    seen: set[str] = set()
    todo = list(step.after)
    while todo:
        name = todo.pop()
        if name == "launch_submit":
            return True
        if name not in seen:
            seen.add(name)
            todo += follows.get(name, ())
    return False


# ------------------------------------------------------------------------------------ the calls


@dataclass(frozen=True)
class Call:
    """One step's request with its values filled in: the fields, the document (a path for the CLI,
    the text for MCP and the API) and the secret text for standard input."""

    fields: dict[str, JsonValue]
    document_path: str | None
    document_text: str | None


def request_of(
    step: WalkStep,
    replies: Mapping[str, Any],
    made: Mapping[str, JsonValue],
    sent: Mapping[str, Mapping[str, str]] | None = None,
) -> Call:
    """The request the walk sends for a step: the example's fields, the bound ones from earlier
    replies, then its walk values; the document from the walk value, the example's path, or the
    request's own text."""
    spec = step.operation.spec
    fields: dict[str, JsonValue] = dict(step.example.request)
    if step.example.expect == "reply":
        for name in list(fields):
            if (bound := binding_for(step.name, name)) is not None:
                fields[name] = resolve(bound, replies, made, fields[name], sent)
    walk_value = step.walk_value
    if walk_value is not None:
        for name, value in walk_value.fields.items():
            if isinstance(value, Omit):
                fields.pop(name, None)
            else:
                fields[name] = resolve(value, replies, made, fields.get(name), sent)
    path = walk_value.document if walk_value and walk_value.document else step.example.document
    text: str | None = None
    if spec.document_field is not None:
        inline = fields.pop(spec.document_field, None)
        if path is not None:
            text = (ROOT / path).read_text(encoding="utf-8")
        elif isinstance(inline, str):
            text = inline
    return Call(fields, path, text)


def resolve(
    value: Value | JsonValue,
    replies: Mapping[str, Any],
    made: Mapping[str, Any],
    given: JsonValue = None,
    sent: Mapping[str, Mapping[str, str]] | None = None,
) -> Any:
    """A walk value or binding as the wire value it stands for (inside an object too); `given` is
    the example's own value, which a `Target` or `Source` keeps the other fields of."""
    if isinstance(value, dict):
        return {key: resolve(item, replies, made, None, sent) for key, item in value.items()}
    if isinstance(value, From):
        return value.read(replies)
    if isinstance(value, Sent):
        return (sent or {})[value.source][value.what]
    if isinstance(value, Made):
        return made[value.name]
    if isinstance(value, Target | Source):
        unit = replies["run_units"]["units"][0]
        target = {
            **(given if isinstance(given, dict) else {}),
            "run_id": replies["launch_submit"]["run_id"],
            "address": unit["address"],
            "attempt": unit["attempt"],
        }
        if isinstance(value, Target):
            return target
        entry = replies["run_entries"]["entries"][-1]
        return {**target, "entry": entry["address"], "position": entry["position"]}
    return value


def cli_argv(step: WalkStep, call: Call, document_path: str | None) -> list[str]:
    """`missionctl <domain> <verb...>` and the flags in today's forms (the page's
    `command_argv`): a list repeats its flag, an object is JSON, a secret is left to standard
    input, the document is `document_path` (a file holding the document's text)."""
    command = commands_of(step.operation)[step.name]
    return command_argv(command, call.fields, document_path)


def mcp_arguments(step: WalkStep, call: Call) -> dict[str, JsonValue]:
    """The tool call's arguments (the page's `tool_arguments`): the fields, the document as text."""
    return tool_arguments(step.operation.spec, call.fields, call.document_text)


def secret_input(step: WalkStep, call: Call) -> str | None:
    """The text `missionctl` reads from standard input for the command's secret flag, if any."""
    command = commands_of(step.operation).get(step.name)
    if command is None:
        return None
    for flag in command.flags:
        if flag.form == "secret" and flag.field in call.fields:
            return str(call.fields[flag.field])
    return None


_COMMANDS: dict[str, CommandSpec] = {}


def commands_of(_operation: BoundOperation | None = None) -> dict[str, CommandSpec]:
    """The `missionctl` command of each published operation, by name (from the snapshot)."""
    if not _COMMANDS:
        from mission_control.domain.surface.surface_generator import cli_commands

        _COMMANDS.update({c.name: c for c in cli_commands(make_operations().snapshot)})
    return _COMMANDS


def as_cli_text(mcp_text: str, commands: Mapping[str, CommandSpec]) -> str:
    """The MCP text of a result with its `next` lines in the CLI's syntax (U17's
    `next_line_for`): what `missionctl` prints for the same result."""
    lines, in_next = [], False
    for line in mcp_text.splitlines():
        if line == "next:":
            in_next = True
        elif line.startswith("request id:"):
            in_next = False
        elif in_next:
            line = "  " + next_line_for("cli", line.strip(), commands)
        lines.append(line)
    return "\n".join(lines)
