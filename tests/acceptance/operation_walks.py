"""The operation walk: every example of every operation on the stack, through `missionctl` and MCP.

Each example in the specs (`materialize(DOMAINS)`, read here; `missionctl` never imports it) is a
call with an expected outcome: a reply, or one exact refusal code. This walk sends each one in the
order `support/example_calls.walk_steps` gives, with values passed from step to step by field
name (`BINDINGS`) and the walk's own values where an example's would write what the walk did not
make or would cost money (`WALK_VALUES`), and holds it to its outcome:

- on both surfaces (an operation on the command line and MCP): `missionctl` first, as text, then
  the MCP tool with the same request id, which is an act's declared repeat. Both outcomes are the
  example's, and the two texts are the same, `next` syntax apart (`as_cli_text`), except for the
  acts whose repeat answers a flag (`REPEAT_FLAGS`): there the MCP reply holds the repeat's flag
  and both texts are kept in the report;
- on one surface: there, `missionctl --json` or the MCP tool;
- on neither (`launch_approve`): `POST /v1/acts/<name>` as the owner, as `./dev send` does;
- a person who is not the tenant's owner (an example whose `caller` is `person` on an operation
  that needs the owner) has no `missionctl` or MCP credential: the walk enrols one with a software
  passkey and calls the API from the page's session, as walk 22 does.

An agent's step is made by the narrowest agent tool profile holding its operation (composer,
watcher or operator, each its own `./dev agent operation-walk-<profile>`), a person's by the owner.
Part A walks every example that needs no run; part B launches the scripted F0 manifest on the
`seed_f0` stack (no model cost), approves it as the owner, starts it, waits for it to end, then
walks the run's reads and control. The walk holds the stack's claim while it runs.

A report, one row per example (operation, example, who, surfaces, the outcome on each, the same
text or why not), is printed and written to `OPERATION_WALK_REPORT` when it is set.

Run, on the stack `./dev up --seed tests/tables/compiler/fixtures/seed_f0` started:
    uv run --no-sync pytest tests/acceptance/operation_walks.py [-k part_a|part_b] -q -s

A walk module run by pytest, not a `./dev accept` key (SPEC P-10): no specification owns these
criteria yet.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
from collections.abc import Iterator, Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4, uuid5

import httpx
import pytest
import yaml
from tests.acceptance.support.example_calls import (
    ROOT,
    Call,
    WalkStep,
    as_cli_text,
    cli_argv,
    commands_of,
    made_values,
    make_operations,
    mcp_arguments,
    needs_run,
    request_of,
    secret_input,
    walk_steps,
)
from tests.acceptance.test_01_architecture import (
    bearer,
    console_script,
    mcp,
    profile_path,
    read_env,
    run_dev,
)
from tests.acceptance.test_04_launch import database

# The acts whose repeat answers a flag: the MCP call (the repeat) must hold it, and its text then
# differs from the first call's by that flag alone, so both texts are kept instead of compared.
REPEAT_FLAGS: dict[str, tuple[str, bool]] = {
    "catalog_put": ("created", False),
    "catalog_retire": ("changed", False),
    "catalog_admit": ("changed", False),
    "launch_start": ("already_active", True),
}
# The acts whose audit row the walk reads (SD-136), with the outcome the row records.
AUDITED = {"catalog_admit": "item_admitted"}
AGENT = "operation-walk"  # each profile's agent is `operation-walk-<profile>`
RUN_SECONDS = 120  # how long the scripted run may take to end
SCRIPTED_MODEL = "model:default@1"  # seed_f0's scripted model: no model is paid for


@dataclass
class Row:
    """One example's line in the report."""

    operation: str
    example: str
    expect: str
    who: str
    surfaces: list[str]
    outcomes: dict[str, str] = field(default_factory=dict)
    text: str = ""  # "same", "repeat flag <name>=<value>", "one surface", or why not
    request_id: str = ""
    state: str = ""  # a reply's own `state` (or its receipt's): what the call did
    problems: list[str] = field(default_factory=list)
    texts: dict[str, str] = field(default_factory=dict)  # kept where the texts are not compared


class OperationWalk:
    """The stack's settings, the walk's credentials, the replies read so far and the report."""

    def __init__(
        self, env: Mapping[str, str], tokens: Mapping[str, str], principals: Mapping[str, str]
    ) -> None:
        self.env = env
        self.tokens = tokens  # by profile name: the owner's installation, or an agent's
        operations = make_operations()
        self.steps = walk_steps(operations)
        self.profiles = {name: set(names) for name, names in operations.snapshot.profiles.items()}
        self.commands = commands_of()
        self.made = made_values(principals)
        self.principals = dict(principals)
        seed = yaml.safe_load(Path(env["MC_INSTALLATION_FILE"]).read_bytes())
        self.owner = str(seed["owner"]["principal"])
        self.replies: dict[str, Any] = {}
        self.sent: dict[str, dict[str, str]] = {}  # each operation's reply example: id, principal
        self.rows: list[Row] = []
        self.stamp = uuid4().hex[:8]
        self.folder = Path(tempfile.mkdtemp(prefix="operation-walk-"))

    # ---------------------------------------------------------------------------- credentials

    def profile_of(self, step: WalkStep) -> str:
        """The `missionctl` profile a step is made with: the owner's for a person, else the agent
        of the narrowest tool profile holding the operation."""
        if step.caller != "agent":
            return self.env["MC_INSTALLATION"]
        holding = [name for name, names in self.profiles.items() if step.name in names]
        assert holding, f"no agent tool profile holds {step.name}"
        narrowest = min(holding, key=lambda name: len(self.profiles[name]))
        return f"{self.env['MC_INSTALLATION']}-{AGENT}-{narrowest}"

    # ---------------------------------------------------------------------------- the surfaces

    def cli(self, step: WalkStep, call: Call, request_id: str, *, as_json: bool) -> tuple[int, str]:
        document = None
        if call.document_path is not None:
            document = str(ROOT / call.document_path)
        elif call.document_text is not None:
            path = self.folder / f"{step.name}-{request_id}.yaml"
            path.write_text(call.document_text, encoding="utf-8")
            document = str(path)
        argv = cli_argv(step, call, document)[1:]
        argv += ["--profile", self.profile_of(step), "--request-id", request_id]
        argv += ["--json"] if as_json else []
        done = subprocess.run(
            [console_script("missionctl"), *argv],
            cwd=ROOT, env={**os.environ, "PYTHONUTF8": "1"}, input=secret_input(step, call),
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
            timeout=120,
        )  # fmt: skip
        return done.returncode, done.stdout.rstrip("\n")

    def mcp(self, step: WalkStep, call: Call, request_id: str) -> dict[str, Any]:
        message = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": step.name,
                "arguments": {**mcp_arguments(step, call), "request_id": request_id},
            },
        }
        answer = mcp(self.env, message, self.tokens[self.profile_of(step)])
        assert answer.status_code == 200, answer.text
        return dict(answer.json()["result"])

    def api(self, step: WalkStep, call: Call, request_id: str) -> dict[str, Any]:
        headers = {**bearer(self.tokens[self.profile_of(step)]), "MC-Request-Id": request_id}
        family = "reads" if step.operation.spec.mode == "read" else "acts"
        answer = httpx.post(
            f"{self.env['MC_API_URL']}/v1/{family}/{step.name}",
            json=mcp_arguments(step, call), headers=headers, timeout=60,
        )  # fmt: skip
        return dict(answer.json())

    def page_session(self, step: WalkStep, call: Call, request_id: str) -> dict[str, Any]:
        """The call as a person who is not the tenant's owner makes it: enrolled by
        `tools/dev/enrol_person.py` with a software passkey, from the page's session."""
        from tests.acceptance.test_22_people_and_grants import Person

        person = Person(dict(self.env), "second")
        enrolled = person.enrol()
        assert enrolled.status_code == 200, enrolled.text
        return dict(person.send(f"/v1/acts/{step.name}", call.fields, request_id).json())

    # ------------------------------------------------------------------------------- one step

    def walk(self, step: WalkStep) -> Row:
        """Send one example and hold it to its outcome; keep its reply for later steps."""
        walk_value = step.walk_value
        expect = walk_value.expect if walk_value and walk_value.expect else step.example.expect
        row = Row(step.name, step.example.title, expect, step.caller, [])
        if expect != step.example.expect:
            row.text = f"the example expects {step.example.expect}; the walk's call {expect}: "
        self.rows.append(row)
        row.request_id = request_id = f"operation-walk-{self.stamp}-{len(self.rows):02d}"
        if step.example.expect == "reply":
            principal = self.principals.get(self.profile_of(step).rsplit("-", 1)[-1], self.owner)
            self.sent[step.name] = {"request_id": request_id, "principal": principal}
        try:
            call = request_of(step, self.replies, self.made, self.sent)
        except (KeyError, IndexError, TypeError) as missing:
            row.problems.append(f"a value it takes from an earlier reply is missing: {missing!r}")
            return row
        scoped_person = step.example.caller == "person" and "owner" in step.operation.spec.needs
        if scoped_person:
            row.who, row.surfaces = "person (not the owner)", ["api (page session)"]
            self.hold(row, "api", outcome_of(self.page_session(step, call, request_id)))
            row.text += "one surface"
        elif step.surfaces == ("api",):
            row.surfaces = ["api"]
            envelope = self.api(step, call, request_id)
            self.hold(row, "api", outcome_of(envelope))
            self.keep(step, envelope, row)
            row.text += "one surface"
        elif step.surfaces == ("cli", "mcp"):
            row.surfaces = ["cli", "mcp"]
            self.both(step, call, request_id, row)
        elif step.surfaces == ("cli",):
            row.surfaces = ["cli"]
            _, printed = self.cli(step, call, request_id, as_json=True)
            envelope = json.loads(printed)
            self.hold(row, "cli", outcome_of(envelope))
            self.keep(step, envelope, row)
            row.text += "one surface"
        else:
            row.surfaces = ["mcp"]
            result = self.mcp(step, call, request_id)
            self.hold(row, "mcp", outcome_of(result["structuredContent"]))
            self.keep(step, result["structuredContent"], row)
            row.text += "one surface"
        if step.name in AUDITED and row.outcomes.get("cli") == "reply":
            self.hold_audit_row(step.name, request_id, row)
        if row.who == "agent":
            row.who = "agent " + self.profile_of(step).rsplit("-", 1)[-1]
        elif row.who in ("person", "owner"):
            row.who = "owner"  # the owner's credential: a person, and the tenant's owner
        return row

    def both(self, step: WalkStep, call: Call, request_id: str, row: Row) -> None:
        exit_code, cli_text = self.cli(step, call, request_id, as_json=False)
        self.hold(row, "cli", cli_outcome(exit_code, cli_text))
        result = self.mcp(step, call, request_id)
        envelope = result["structuredContent"]
        self.hold(row, "mcp", outcome_of(envelope))
        if bool(result.get("isError")) != bool(envelope.get("refusals")):
            row.problems.append("isError does not say whether the call was refused")
        self.keep(step, envelope, row)
        mcp_text = result["content"][0]["text"]
        flag = REPEAT_FLAGS.get(step.name)
        if flag is not None and "reply" in envelope:
            name, repeated = flag
            row.text += f"repeat flag {name}={json.dumps(repeated)}"
            row.texts = {"cli": cli_text, "mcp": mcp_text}
            if envelope["reply"].get(name) is not repeated:
                row.problems.append(f"the repeat's {name} is {envelope['reply'].get(name)!r}")
            return
        expected = as_cli_text(mcp_text, self.commands)
        if expected == cli_text:
            row.text += "same"
        else:
            row.text += "different"
            row.texts = {"cli": cli_text, "mcp as cli": expected}
            row.problems.append("the CLI text is not the MCP text")

    def hold(self, row: Row, surface: str, outcome: str) -> None:
        row.outcomes[surface] = outcome
        if outcome != row.expect:
            row.problems.append(f"{surface}: expected {row.expect}, got {outcome}")

    def keep(self, step: WalkStep, envelope: Mapping[str, Any], row: Row | None = None) -> None:
        """An example's reply, for the values later steps take from it (`BINDINGS`)."""
        reply = envelope.get("reply")
        if not isinstance(reply, dict):
            return
        if row is not None:
            receipt = reply.get("receipt")
            state = receipt.get("state") if isinstance(receipt, dict) else reply.get("state")
            row.state = str(state) if state is not None else ""
        if step.example.expect == "reply":
            self.replies[step.name] = reply

    def hold_audit_row(self, name: str, request_id: str, row: Row) -> None:
        """SD-136 for an act the walk makes as the owner: one audit row under the first call's
        request id (the repeat adds none), its id derived from that id, the owner as its subject
        and as its only actor, a person, by the owner's grant, with the act's outcome."""
        seed = yaml.safe_load(Path(self.env["MC_INSTALLATION_FILE"]).read_bytes())
        tenant, owner = UUID(seed["tenant"]["id"]), seed["owner"]["principal"]
        with database(dict(self.env)) as connection:
            rows = connection.execute(
                "SELECT id, subject_id, actor_chain, authority, outcome "
                "FROM mission_control.audit_row WHERE operation = %s AND request_id = %s",
                (name, request_id),
            ).fetchall()
        expected = [
            (
                uuid5(tenant, f"audit/{name}/{request_id}"),
                UUID(owner),
                [{"kind": "person", "principal": owner}],
                {"grant": "owner"},
                AUDITED[name],
            )
        ]
        found = [
            (row_id, subject, [{k: a[k] for k in ("kind", "principal")} for a in actors], auth, out)
            for row_id, subject, actors, auth, out in rows
        ]
        if found != expected:
            row.problems.append(f"audit rows {found!r}, expected {expected!r}")
        else:
            row.text += f"; audit row {AUDITED[name]} (SD-136)"

    # --------------------------------------------------------------------------------- the run

    def wait_for_run_end(self) -> dict[str, Any]:
        """`run_show` of the walk's run until it says the run ended (polling, at most
        RUN_SECONDS): the run's reads are stable then."""
        run_id = self.replies["launch_submit"]["run_id"]
        deadline = time.monotonic() + RUN_SECONDS
        while True:
            message = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "run_show", "arguments": {"run_id": run_id}},
            }
            token = self.tokens[f"{self.env['MC_INSTALLATION']}-{AGENT}-watcher"]
            shown = mcp(self.env, message, token).json()["result"]["structuredContent"]["reply"]
            if shown["status"] == "ended" or time.monotonic() > deadline:
                return dict(shown)
            time.sleep(2)

    def report(self) -> str:
        lines = [f"{'#':>2} {'operation':<24} {'who':<16} {'outcome':<34} text / example"]
        for number, row in enumerate(self.rows, 1):
            outcome = ", ".join(f"{s} {o}" for s, o in row.outcomes.items())
            mark = f" [state {row.state}]" if row.state else ""
            mark += "" if not row.problems else "  FAILED: " + "; ".join(row.problems)
            lines.append(
                f"{number:>2} {row.operation:<24} {row.who:<16} {outcome:<34} "
                f"{row.text}: {row.example}{mark}"
            )
        return "\n".join(lines)


def outcome_of(envelope: Mapping[str, Any]) -> str:
    """`reply`, or the first refusal's code."""
    refusals = envelope.get("refusals") or []
    return str(refusals[0]["code"]) if refusals else "reply"


def cli_outcome(exit_code: int, text: str) -> str:
    """The outcome `missionctl` printed: `reply` for exit 0, else the first refusal's code (the
    line under `Refused: ...`)."""
    if exit_code == 0:
        return "reply"
    lines = text.splitlines()
    if len(lines) >= 2 and lines[0].startswith("Refused:"):
        return lines[1].strip().split(" ")[0].split(":")[0]
    return f"exit {exit_code}"


def mint_agents(env: Mapping[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    """The owner's token and one agent for each tool profile, `./dev agent operation-walk-<p>
    --tool-profile <p>` (installing it again with the same grants is accepted): the tokens by
    `missionctl` profile, and the agents' principals by tool profile."""
    tokens = {env["MC_INSTALLATION"]: read_token(profile_path(env))}
    principals = {}
    for profile in ("composer", "watcher", "operator"):
        done = run_dev("agent", f"{AGENT}-{profile}", "--tool-profile", profile)
        assert done.returncode == 0, done.stderr
        principals[profile] = str(json.loads(done.stdout)["principal"])
        name = f"{env['MC_INSTALLATION']}-{AGENT}-{profile}"
        tokens[name] = read_token(profile_path(env).with_name(f"{name}.json"))
    return tokens, principals


def read_token(path: Path) -> str:
    return str(json.loads(path.read_text(encoding="utf-8"))["token"])


@pytest.fixture(scope="module")
def walk() -> Iterator[OperationWalk]:
    # tools/dev, on the path since example_calls put it there: the claim as `./dev accept` takes it.
    from dev_accept import give_back_stack_claim, take_stack_claim
    from toolchain import find_uv

    uv = find_uv()
    assert uv is not None, "uv is not on the path"
    taken = take_stack_claim(uv)
    walking: OperationWalk | None = None
    try:
        env = read_env()
        walking = OperationWalk(env, *mint_agents(env))
        yield walking
    finally:
        if taken is not None:
            give_back_stack_claim(uv, taken)
        if walking is not None:
            text = walking.report()
            print("\n" + text)
            target = os.environ.get("OPERATION_WALK_REPORT")
            if target:
                rows = [asdict(row) for row in walking.rows]
                document = {
                    "steps": len(walking.rows),
                    "rows": rows,
                    "made": walking.made,
                    "replies": walking.replies,  # the last reply of each operation, for its ids
                }
                Path(target).write_text(
                    json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
                )


def walk_part(walking: OperationWalk, part_b: bool) -> list[Row]:
    rows = []
    waited = False
    for step in walking.steps:
        if needs_run(step, walking.steps) != part_b:
            continue
        if part_b and not waited and "launch_start" in step.after:
            ended = walking.wait_for_run_end()
            assert ended["status"] == "ended", ended
            waited = True
        rows.append(walking.walk(step))
    return rows


def failures(rows: list[Row]) -> list[str]:
    return [
        f"{row.operation} ({row.example}): {'; '.join(row.problems)}"
        for row in rows
        if row.problems
    ]


def test_part_a_every_example_without_a_run(walk: OperationWalk) -> None:
    """Catalog, workflow (not publish), access (not request), system, a run that does not exist,
    and every example the edge refuses before a handler runs."""
    rows = walk_part(walk, part_b=False)
    assert rows
    assert not failures(rows), "\n".join(failures(rows))


def test_part_b_the_run(walk: OperationWalk) -> None:
    """Launch F0 (scripted), approve it as the owner, start it; the run's reads once it ended;
    control; `access_request`; `workflow_publish` of the run's workflow."""
    prepare_part_b(walk)
    rows = walk_part(walk, part_b=True)
    assert rows
    assert not failures(rows), "\n".join(failures(rows))
    ended = walk.wait_for_run_end()
    assert (ended["status"], ended["result"], ended["accepted"]) == ("ended", "completed", True)
    # No paid model call: every session of the run started on the scripted model.
    started = [
        entry["facts"]["model"]
        for entry in walk.replies["run_entries"]["entries"]
        if entry["kind"] == "session_started"
    ]
    assert started and set(started) == {SCRIPTED_MODEL}, started


def prepare_part_b(walking: OperationWalk) -> None:
    """Compose's check, which part B's submit reads and part A makes, made again over MCP when part
    B runs alone. Not a row of the report."""
    if "workflow_compose" in walking.replies:
        return
    step = next(s for s in walking.steps if s.name == "workflow_compose")
    call = request_of(step, walking.replies, walking.made)
    result = walking.mcp(step, call, f"operation-walk-{walking.stamp}-prepare")
    walking.keep(step, result["structuredContent"])
