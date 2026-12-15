"""The run and evidence runners of `./dev` (MCB-16): drive one workflow run on the local stack.

    ./dev send MANIFEST [--input NAME=VALUE]... [--inputs-file F] [--no-approve] [--profile P]
    ./dev watch RUN_ID [--timeout SECONDS] [--interval SECONDS] [--transcript FILE] [--profile P]
    ./dev record RUN_ID [--kind KIND]... [--address PREFIX] [--limit N] [--profile P]
    ./dev evidence RUN_ID [--out DIR] [--objective TEXT] [--receipt FILE] [--profile P]
    ./dev evidence --check DIR

They are clients of the API process, as `missionctl` is: each reads one `missionctl` profile (01,
5.8; `--profile <installation>`, or the owner's) and calls the operations of the registry over
HTTP, `/v1/acts/<operation>` and `/v1/reads/<operation>`. They add no operation and hold no
credential of their own. `send` is the owner's route: `workflow_compose`, `launch_submit`,
`launch_plan`, then `launch_approve` (person only, API only) and `launch_start`. With an agent's
profile, or `--no-approve`, it stops at the pending approval and prints what a person must answer.
`watch` follows `run_show` and `run_units` to the run's end. `record` pages `run_entries`.
`evidence` reopens every submitted output by `run_entry`, checks its bytes against the hash the
record holds, and writes them, the run's transcript (`tools/record/paid_transcript.py`) and a
receipt into one folder that outlives the stack; `--check` re-hashes that folder against its
receipt with no stack at all.

A scripted run costs nothing: start the stack with `./dev up --seed <seed folder>` (the fixtures'
seeds are `tests/tables/compiler/fixtures/seed_f0` and `seed_f1`), whose scripted model replaces
the vendor model (SD-164).

Exit codes, as `./dev`'s: 0 done (`watch`: the run ended completed and accepted); 1 a refusal, a
run that ended otherwise or is still running at `--timeout`, or evidence whose bytes disagree with
the record; 2 usage; 3 the stack does not answer or no profile is found. Runs in the repository's
environment (`uv run`): it needs httpx and `mission_control`.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import subprocess
import sys
import time
from base64 import b64decode
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.record.paid_transcript import export_transcript, pages  # noqa: E402
from tools.record.run_review import RunReview  # noqa: E402
from tools.record.run_timeline import Timeline  # noqa: E402

from mission_control.adapters.local.missionctl_profile import (  # noqa: E402
    MissionctlProfile,
    ProfileRefused,
    read_profile,
)

SNAPSHOT = ROOT / ".generated" / "registry.json"  # the registry this tree serves (./dev docs)
DEFAULT_EVIDENCE = Path(".generated") / "runs"
RECEIPT = "receipt.json"
TRANSCRIPT = "transcript.md"
TRANSCRIPT_JSONL = "transcript.jsonl"
# Reopening bodies under the current grant is more expensive than polling the overview.
TRANSCRIPT_INTERVAL = 15.0
SUFFIXES = {"application/json": ".json", "text/markdown": ".md", "text/plain": ".txt"}


class Refused(Exception):
    """An operation's refusal, or a run that breaks a runner's promise: exit 1. `codes` holds the
    refusal's codes, when an operation gave them."""

    def __init__(self, message: str, codes: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.codes = codes


class Usage(Exception):
    """An input the runner cannot read: exit 2, as argparse's own usage errors."""


class NotReady(Exception):
    """No profile, or a server that does not answer: exit 3."""


class Disconnected(NotReady):
    """Transport interruption. Only watch retries, and only for reads."""


def say(message: str) -> None:
    print(f"dev: {message}", file=sys.stderr, flush=True)


def emit(data: object) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False), flush=True)


# ------------------------------------------------------------------------------ the client


class Client:
    """One profile's calls to the API process. `read` and `act` return an operation's reply."""

    def __init__(self, profile: MissionctlProfile) -> None:
        self.profile = profile
        self.modes = read_modes()
        self.http = httpx.Client(
            base_url=profile.server,
            headers={"Authorization": "Bearer " + profile.token},
            timeout=45,
            trust_env=False,
        )

    def call(
        self,
        operation: str,
        fields: Mapping[str, Any],
        document: bytes | None = None,
        *,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        # The route of an operation is its mode's, as the API binder builds it (01, A3).
        mode = self.modes.get(operation)
        if mode is None:
            raise NotReady(f"{operation} is not in {SNAPSHOT}: ./dev docs --snapshot")
        family = "reads" if mode == "read" else "acts"
        headers = {"MC-Request-Id": request_id or uuid4().hex}
        try:
            if document is None:
                response = self.http.post(
                    f"/v1/{family}/{operation}", json=dict(fields), headers=headers
                )
            else:
                parts = {
                    "manifest": ("manifest.yaml", document),
                    "request": (None, json.dumps(dict(fields)), "application/json"),
                }
                response = self.http.post(f"/v1/{family}/{operation}", files=parts, headers=headers)
        except httpx.TransportError as error:
            raise Disconnected(
                f"the API at {self.profile.server} does not answer ({type(error).__name__}):"
                " ./dev up, then ./dev status"
            ) from None
        try:
            envelope = response.json()
        except ValueError:
            envelope = None
        if not isinstance(envelope, dict) or not ("reply" in envelope or "refusals" in envelope):
            message = f"{operation}: HTTP {response.status_code}, not an envelope"
            if mode == "read" and response.status_code in {502, 503, 504}:
                raise Disconnected(message)
            raise Refused(message)
        if response.status_code != 200 or envelope.get("reply") is None:
            codes = tuple(str(item.get("code")) for item in envelope.get("refusals") or [])
            raise Refused(f"{operation} refused: {describe_refusals(envelope)}", codes)
        reply: dict[str, Any] = envelope["reply"]
        return reply

    def read(self, operation: str, fields: Mapping[str, Any]) -> dict[str, Any]:
        """The transcript exporter's `read`: a lost body is a state, not a refusal."""
        try:
            return self.call(operation, fields)
        except Refused as error:
            if operation == "run_entry" and "BODY_LOST" in error.codes:
                return {"state": "lost"}
            raise


def read_modes() -> dict[str, str]:
    """Each operation's mode (`read` or `act`), from the registry's snapshot of this tree."""
    try:
        entries = json.loads(SNAPSHOT.read_text(encoding="utf-8"))["entries"]
    except (OSError, ValueError, KeyError):
        raise NotReady(f"no registry snapshot at {SNAPSHOT}: ./dev docs --snapshot") from None
    return {name: str(entry["mode"]) for name, entry in entries.items()}


def describe_refusals(envelope: Mapping[str, Any]) -> str:
    items = envelope.get("refusals") or []
    if not items:
        return json.dumps(envelope)[:400]
    return "; ".join(
        f"{item.get('code')}"
        + (f" ({item['reason']})" if item.get("reason") else "")
        + (f" at {item['where']}" if item.get("where") else "")
        + (f": {item['remedy']}" if item.get("remedy") else "")
        for item in items
    )


def open_client(profile: str | None) -> Client:
    try:
        return Client(read_profile(profile))
    except ProfileRefused as error:
        raise NotReady(
            f"no missionctl profile: {error}. `./dev up` writes the owner's,"
            " <home>/.missionctl/<installation>.json"
        ) from None


# ------------------------------------------------------------------------------------ send


def read_inputs(pairs: list[str], inputs_file: Path | None) -> dict[str, Any]:
    """`--inputs-file` (a JSON object) first, then each `--input NAME=VALUE`; a VALUE that reads
    as JSON is that value, and otherwise the text as given."""
    inputs: dict[str, Any] = {}
    if inputs_file is not None:
        try:
            loaded = json.loads(inputs_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise Usage(f"--inputs-file {inputs_file}: {error}") from None
        if not isinstance(loaded, dict):
            raise Usage(f"--inputs-file {inputs_file} is not a JSON object")
        inputs.update(loaded)
    for pair in pairs:
        name, equals, value = pair.partition("=")
        if not equals or not name:
            raise Usage(f"--input takes NAME=VALUE, not {pair!r}")
        try:
            inputs[name] = json.loads(value)
        except ValueError:
            inputs[name] = value
    return inputs


def send(client: Client, manifest: Path, inputs: dict[str, Any], approve: bool) -> dict[str, Any]:
    document = manifest.read_bytes()
    composed = client.call("workflow_compose", {}, document)
    checked = composed["check"]
    if composed["outcome"] != "passed" or checked is None:
        refusals = (checked or composed["validate"])["refusals"]
        raise Refused(f"workflow_compose: {composed['outcome']}: {json.dumps(refusals)[:800]}")
    seal = client.call(
        "launch_submit",
        {
            "workflow_id": checked["workflow_id"],
            "lock_hash": checked["lock"]["hash"],
            "inputs": inputs,
        },
        document,
    )
    plan = client.call("launch_plan", {"run_id": seal["run_id"]})
    sent: dict[str, Any] = {
        "run_id": seal["run_id"],
        "workflow_id": seal["workflow_id"],
        "check_result": checked["check_result"],
        "lock_hash": checked["lock"]["hash"],
        "warnings": [warning["code"] for warning in checked["warnings"]],
        "approval_id": seal["approval_id"],
        "configuration_hash": seal["configuration_hash"],
        "plan_hash": seal["plan_hash"],
        "plan_characters": plan["size"],
        "approval": seal["approval_state"],
        "started": False,
    }
    if not approve or client.profile.kind != "owner":
        sent["next"] = (
            "a person answers the approval (POST /v1/acts/launch_approve with approval_id,"
            f" configuration_hash, plan_hash, renderer_version {plan['renderer_version']},"
            " answer yes), then"
            f" missionctl launch start --run-id {seal['run_id']}"
        )
        return sent
    answered = client.call(
        "launch_approve",
        {key: seal[key] for key in ("approval_id", "configuration_hash", "plan_hash")}
        | {"renderer_version": plan["renderer_version"], "answer": "yes"},
    )
    started = client.call("launch_start", {"run_id": seal["run_id"]})
    sent.update(
        approval=answered["state"],
        started=started["workflow"] == "started" or bool(started["already_active"]),
        decision_id=started["decision_id"],
        next=f"./dev watch {seal['run_id']}",
    )
    return sent


# ----------------------------------------------------------------------------------- watch


class WatchReads:
    """Retry one interrupted page without discarding the timeline or repeating an act."""

    def __init__(self, client: Client, deadline: float) -> None:
        self.client = client
        self.modes = getattr(client, "modes", {})
        self.deadline = deadline

    def read(self, operation: str, fields: Mapping[str, Any]) -> dict[str, Any]:
        if self.modes and self.modes.get(operation) != "read":
            raise NotReady(f"{operation} is not a watch read")
        delay = 0.5
        until = min(self.deadline, time.monotonic() + 30)
        while True:
            try:
                return self.client.read(operation, fields)
            except Disconnected:
                if time.monotonic() + delay >= until:
                    raise
                say(f"API unavailable during {operation}. Retrying this read in {delay:g}s.")
                time.sleep(delay)
                delay = min(4, delay * 2)


def read_timeline(client: Client | WatchReads, timeline: Timeline) -> Timeline | None:
    """Older installations and entry-only readers can still export their public entries."""
    if "run_feed" not in getattr(client, "modes", {}):
        return None
    try:
        return timeline.refresh(client.read)
    except Refused as exc:
        if timeline.cursor is not None or not exc.codes:
            raise
        say(f"Timeline unavailable ({', '.join(exc.codes)}). Reading entries only.")
        return None


def watch(
    client: Client, run_id: str, timeout: float, interval: float, transcript: Path | None = None
) -> int:
    """One JSON line each time the run's status, units or waiting change; the end's view last."""
    deadline = time.monotonic() + timeout
    reads = WatchReads(client, deadline)
    seen = None
    refresh_at = 0.0
    rendered = None
    timeline = Timeline(run_id)
    while True:
        view = reads.read("run_show", {"run_id": run_id})
        if transcript is not None:
            now_seconds = time.monotonic()
            state = (view["position"], view["status"])
            if state != rendered and (
                now_seconds >= refresh_at or now_seconds >= deadline or view["status"] == "ended"
            ):
                export_transcript(
                    reads.read,
                    run_id,
                    "Mission record",
                    transcript,
                    overview=view,
                    timeline=read_timeline(reads, timeline),
                )
                refresh_at = time.monotonic() + TRANSCRIPT_INTERVAL
                rendered = state
        counts = {state: count for state, count in view["units"].items() if count}
        line = {"status": view["status"], "units": counts, "waiting": view["waiting"]}
        if view["waiting"]:
            line["waits"] = read_waits(reads, run_id)
        if line != seen:
            print(json.dumps({"at": now(), **line}, ensure_ascii=False), flush=True)
            seen = line
        if view["status"] == "ended":
            units = list(pages(reads.read, run_id, "run_units", "units"))
            emit(
                {
                    "run_id": run_id,
                    "result": view["result"],
                    "accepted": view["accepted"],
                    "started_at": view["started_at"],
                    "ended_at": view["ended_at"],
                    "units": [
                        {"address": u["address"], "status": u["status"], "reason": u["reason"]}
                        for u in units
                    ],
                    "next": f"./dev evidence {run_id}",
                }
            )
            return 0 if view["result"] == "completed" and view["accepted"] else 1
        if time.monotonic() >= deadline:
            faulted = [w["address"] for w in line.get("waits", []) if w["wait_detail"] == "fault"]
            say(
                f"the run is still {view['status']} after {int(timeout)} seconds"
                + (f"; it waits on {sorted(view['waiting'])}" if view["waiting"] else "")
                + (
                    f"; {', '.join(faulted)} stopped on a fault: ./dev record {run_id} --kind"
                    " fault says which, and ./dev status shows the seed the processes read"
                    if faulted
                    else ""
                )
            )
            return 1
        time.sleep(interval)


def read_waits(client: Client | WatchReads, run_id: str) -> list[dict[str, Any]]:
    """Each unit that waits or is blocked, with why: a wait on a person whose detail is `fault`
    is a fault no person can mend (such as a scripted model with no script for the stage, on a
    stack not started with the fixture's seed: `./dev status` shows the seed); its fault entry is
    `./dev record RUN_ID --kind fault`."""
    waits = []
    for unit in pages(client.read, run_id, "run_units", "units"):
        if unit["status"] in ("waiting", "blocked", "paused"):
            waits.append(
                {
                    key: unit[key]
                    for key in ("address", "status", "wait_reason", "wait_detail", "reason")
                }
            )
    return waits


def now() -> str:
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------------- record


def record(
    client: Client, run_id: str, kinds: list[str], address: str | None, limit: int | None
) -> dict[str, Any]:
    rows = []
    counts: Counter[str] = Counter()
    for row in pages(client.read, run_id, "run_entries", "entries", limit=100, budget=32000):
        counts[row["kind"]] += 1
        if kinds and row["kind"] not in kinds:
            continue
        if address and not row["address"].startswith(address):
            continue
        body = row["body"]
        rows.append(
            {
                "position": row["position"],
                "address": row["address"],
                "kind": row["kind"],
                "state": row["state"],
                "facts": row["facts"],
                "uses": row.get("uses", []),
                "body": None
                if body is None
                else {k: body.get(k) for k in ("state", "hash", "size")},
            }
        )
        if limit is not None and len(rows) >= limit:
            break
    return {"run_id": run_id, "entries": rows, "shown": len(rows), "kinds_read": dict(counts)}


# -------------------------------------------------------------------------------- evidence


def read_body(client: Client, run_id: str, address: str) -> bytes:
    """An entry's whole body, through `run_entry`'s pages (text or base64 as the reply gives it);
    the offsets are bytes."""
    pieces: list[bytes] = []
    offset = 0
    while True:
        page = client.read(
            "run_entry", {"run_id": run_id, "address": address, "offset": offset, "limit": 32000}
        )
        if page["state"] != "present":
            raise Refused(f"{address}: the body is {page['state']}")
        text = page.get("text")
        pieces.append(text.encode("utf-8") if text is not None else b64decode(page["base64"]))
        cursor = page["next"]
        if cursor is None:
            return b"".join(pieces)
        if cursor <= offset:
            raise Refused(f"{address}: run_entry's cursor stopped advancing")
        offset = cursor


def sha256(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def output_file(stage: str, name: str, media_type: str | None) -> Path:
    suffix = SUFFIXES.get((media_type or "").partition(";")[0], ".bin")
    return Path("outputs") / stage / f"{name}{suffix}"


def export_workspace_file(
    client: Client, run_id: str, folder: Path, row: dict[str, Any]
) -> dict[str, Any]:
    """Keep agent-supplied paths in the index only. Never recreate them on the host."""
    facts = row["facts"]
    address = row["address"]
    body = row.get("body") or {}
    data = read_body(client, run_id, address)
    digest = sha256(data)
    if any(meta.get("hash") != digest or meta.get("size") != len(data) for meta in (body, facts)):
        raise Refused(f"{address}: workspace file differs from its record")
    suffix = SUFFIXES.get(body.get("media_type"), ".bin")
    path = Path("workspace") / (hashlib.sha256(address.encode()).hexdigest() + suffix)
    target = folder / path
    target.parent.mkdir(exist_ok=True)
    if target.is_symlink() or target.parent.resolve().parent != folder.resolve():
        raise Refused("workspace export escaped the evidence folder")
    target.write_bytes(data)
    return {
        "address": address,
        "path": facts["path"],
        "file": path.as_posix(),
        "status": facts["status"],
        "recorded_hash": digest,
        "recorded_size": len(data),
    }


def evidence(
    client: Client,
    run_id: str,
    folder: Path,
    objective: str,
    receipt: Path | None,
    *,
    workspace: bool = False,
) -> dict[str, Any]:
    run = client.call("run_show", {"run_id": run_id})
    units = list(pages(client.read, run_id, "run_units", "units"))
    outputs = []
    artifacts = []
    transfers: list[dict[str, Any]] = []
    openings = []
    usage: Counter[str] = Counter()
    emitted_paths: set[Path] = set()
    entries = 0
    folder.mkdir(parents=True, exist_ok=True)
    review = RunReview()

    def capture(row: dict[str, Any]) -> None:
        nonlocal entries
        review.observe(row)
        entries += 1
        if workspace and row["kind"] == "artifact":
            artifacts.append(export_workspace_file(client, run_id, folder, row))
        if row["kind"] == "input_opened":
            facts = row["facts"]
            openings.append(
                {
                    "recipient": row["address"].rsplit("/entry:", 1)[0],
                    "position": row["position"],
                    **({"page": facts["page"]} if "page" in facts else {}),
                    **{
                        key: facts.get(key)
                        for key in (
                            "binding",
                            "placement",
                            "revision_id",
                            "hash",
                            "plan_hash",
                            "call_id",
                        )
                    },
                }
            )
        if row["kind"] == "model_call":
            usage["model_calls"] += 1
            for key in ("input_tokens", "cache_read_tokens", "output_tokens"):
                value = row["facts"].get(key)
                usage[key] += value if isinstance(value, int) else 0
        if row["kind"] != "output_submitted":
            return
        body = row["body"] or {}
        data = read_body(client, run_id, row["address"])
        stage = row["address"].split("/", 1)[0]
        name = row["facts"]["name"]
        path = output_file(stage, name, body.get("media_type"))
        if path in emitted_paths:
            # A second intent or a person edit has its own immutable entry address.
            parts = row["address"].split("/")[1:]
            path = (
                path.parent
                / "_revisions"
                / Path(*(part.replace(":", "-") for part in parts))
                / path.name
            )
        emitted_paths.add(path)
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_bytes(data)
        outputs.append(
            {
                "stage": stage,
                "unit": row["address"].split("/attempt:", 1)[0],
                "position": row["position"],
                "name": name,
                "address": row["address"],
                "file": path.as_posix(),
                "recorded_hash": body.get("hash"),
                "recorded_size": body.get("size"),
                "opened_hash": sha256(data),
                "opened_size": len(data),
                "matches": body.get("hash") == sha256(data) and body.get("size") == len(data),
            }
        )

    priced = json.loads(receipt.read_bytes()) if receipt else None
    timeline = read_timeline(client, Timeline(run_id))
    export_transcript(
        client.read,
        run_id,
        objective,
        folder / TRANSCRIPT,
        priced,
        overview=run,
        transfers=transfers,
        timeline=timeline,
        units=units,
        on_entry=capture,
        jsonl=True,
    )
    written = {
        "run_id": run_id,
        "objective": objective,
        "server": client.profile.server,
        "commit": git_head(),
        "written_at": now(),
        "run": {
            key: run[key]
            for key in ("workflow_id", "status", "result", "accepted", "started_at", "ended_at")
        },
        "units": [
            {"address": u["address"], "status": u["status"], "reason": u["reason"]} for u in units
        ],
        "outputs": outputs,
        "workspace": artifacts,
        "position_at_start": run.get("position"),
        "continuity": review.index(run, units, timeline),
        "transfers": transfers,
        "openings": openings,
        "usage": dict(usage),
        "priced_receipt": None if receipt is None else str(receipt),
        "provider_cost_usd": None if priced is None else priced.get("recorded_usd"),
        "entries_read": entries,
        "transcript": TRANSCRIPT,
        "transcript_hash": sha256((folder / TRANSCRIPT).read_bytes()),
        "transcript_jsonl": TRANSCRIPT_JSONL,
        "transcript_jsonl_hash": sha256((folder / TRANSCRIPT_JSONL).read_bytes()),
    }
    report = review.render(written)
    (folder / "review.html").write_bytes(report)
    written["review_hash"] = sha256(report)
    (folder / RECEIPT).write_text(
        json.dumps(written, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
    )
    return written


def check_evidence(folder: Path) -> list[str]:
    """What disagrees between a folder's files and its receipt; empty when all agree: each listed
    output and the transcript re-hashed, and no output the receipt does not list."""
    try:
        receipt = json.loads((folder / RECEIPT).read_text(encoding="utf-8"))
        listed = [*receipt["outputs"], *receipt.get("workspace", [])]
    except (OSError, ValueError, KeyError, TypeError) as error:
        return [f"{RECEIPT} cannot be read as a receipt: {error}"]
    transcript = folder / TRANSCRIPT
    problems = []
    if "transcript_jsonl_hash" in receipt:
        records = folder / TRANSCRIPT_JSONL
        if (
            not records.is_file()
            or sha256(records.read_bytes()) != receipt["transcript_jsonl_hash"]
        ):
            problems.append(f"{TRANSCRIPT_JSONL} is missing or differs from the receipt")
    if "review_hash" in receipt:
        review = folder / "review.html"
        if not review.is_file() or sha256(review.read_bytes()) != receipt["review_hash"]:
            problems.append("review.html is missing or differs from the receipt")
    if not transcript.is_file():
        problems.append(f"{TRANSCRIPT} is missing")
    elif (
        "transcript_hash" in receipt
        and sha256(transcript.read_bytes()) != receipt["transcript_hash"]
    ):
        problems.append(f"{TRANSCRIPT} does not hash to {receipt.get('transcript_hash')}")
    files = {output["file"] for output in listed}
    if len(files) != len(listed):
        problems.append("Multiple output entries name the same export file")
    for directory in ("outputs", "workspace"):
        outputs = folder / directory
        for path in sorted(outputs.rglob("*") if outputs.is_dir() else []):
            if path.is_file() and path.relative_to(folder).as_posix() not in files:
                problems.append(f"{path.relative_to(folder).as_posix()} is not in the receipt")
    for output in listed:
        path = folder / output["file"]
        if not path.is_file():
            problems.append(f"{output['file']} is missing")
        elif sha256(path.read_bytes()) != output["recorded_hash"]:
            problems.append(f"{output['file']} does not hash to {output['recorded_hash']}")
    return problems


def git_head() -> str | None:
    done = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True, check=False
    )
    return done.stdout.strip() or None


# ------------------------------------------------------------------------------------ main


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="./dev", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="verb", required=True)
    p_send = sub.add_parser(
        "send",
        help="check, submit, approve as the owner and start one workflow run",
        description="Example (scripted, $0, after ./dev up --seed"
        " tests/tables/compiler/fixtures/seed_f0):\n  ./dev send"
        ' tests/tables/compiler/fixtures/manifests/f0.yaml --input topic="agent SDKs"',
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_send.add_argument("manifest", type=Path, help="the manifest file (YAML)")
    p_send.add_argument(
        "--input",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="one workflow input; VALUE is JSON when it parses as JSON",
    )
    p_send.add_argument("--inputs-file", type=Path, help="the inputs as one JSON object")
    p_send.add_argument(
        "--no-approve",
        action="store_true",
        help="stop at the pending approval, as an agent's profile does",
    )
    p_watch = sub.add_parser(
        "watch",
        help="follow a run to its end: one JSON line per change",
        description="Example: ./dev watch 72b0e6e3-079b-5361-941b-2bcde7540aeb --timeout 120",
    )
    p_watch.add_argument("run_id", type=UUID)
    p_watch.add_argument("--timeout", type=float, default=300.0, help="seconds (default 300)")
    p_watch.add_argument("--interval", type=float, default=1.0, help="seconds between reads")
    p_watch.add_argument(
        "--transcript", type=Path, help="refresh this Markdown file during the run and at its end"
    )
    p_record = sub.add_parser(
        "record",
        help="a run's record entries, paged: kind, address, state, body hash",
        description="Examples:\n  ./dev record RUN_ID\n"
        "  ./dev record RUN_ID --kind output_submitted",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_record.add_argument("run_id", type=UUID)
    p_record.add_argument("--kind", action="append", default=[], help="only entries of KIND")
    p_record.add_argument("--address", help="only entries whose address starts with this")
    p_record.add_argument("--limit", type=int, help="at most N entries")
    p_evidence = sub.add_parser(
        "evidence",
        help="a run's outputs reopened by hash, its transcript and a receipt",
        description="Examples:\n  ./dev evidence RUN_ID\n  ./dev evidence RUN_ID --out DIR"
        ' --receipt paid.json --objective "what it proves"\n  ./dev evidence --check DIR',
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p_evidence.add_argument("run_id", type=UUID, nargs="?")
    p_evidence.add_argument(
        "--workspace", action="store_true", help="also reopen and verify captured workspace files"
    )
    p_evidence.add_argument(
        "--out", type=Path, help=f"default {DEFAULT_EVIDENCE.as_posix()}/RUN_ID"
    )
    p_evidence.add_argument(
        "--objective",
        default="What this run proves: not stated.",
        help="one sentence: what the run proves",
    )
    p_evidence.add_argument(
        "--receipt", type=Path, help="a priced receipt (paid F1 format), for the reconciled cost"
    )
    p_evidence.add_argument(
        "--check",
        type=Path,
        metavar="DIR",
        help="re-hash a written folder against its receipt; no stack needed",
    )
    for sub_parser in (p_send, p_watch, p_record, p_evidence):
        sub_parser.add_argument("--profile", help="the installation whose profile to use")
    return parser


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    args = build_parser().parse_args(argv)
    try:
        if args.verb == "evidence" and args.check is not None:
            problems = check_evidence(args.check)
            for problem in problems:
                say(problem)
            emit({"folder": str(args.check), "agrees": not problems})
            return 1 if problems else 0
        if args.verb == "evidence" and args.run_id is None:
            say("evidence takes RUN_ID, or --check DIR")
            return 2
        # A send's inputs are read first: a usage error is 2 whether or not the stack answers.
        inputs = read_inputs(args.input, args.inputs_file) if args.verb == "send" else {}
        client = open_client(args.profile)
        run_id = str(getattr(args, "run_id", "") or "")
        if args.verb == "send":
            emit(send(client, args.manifest, inputs, not args.no_approve))
            return 0
        if args.verb == "watch":
            return watch(client, run_id, args.timeout, args.interval, args.transcript)
        if args.verb == "record":
            emit(record(client, run_id, args.kind, args.address, args.limit))
            return 0
        folder = args.out or ROOT / DEFAULT_EVIDENCE / run_id
        written = evidence(
            client, run_id, folder, args.objective, args.receipt, workspace=args.workspace
        )
        bad = [output["file"] for output in written["outputs"] if not output["matches"]]
        emit(
            {
                "folder": str(folder),
                "outputs": len(written["outputs"]),
                "workspace_files": len(written["workspace"]),
                "disagree": bad,
                "transcript": str(folder / TRANSCRIPT),
                "receipt": str(folder / RECEIPT),
            }
        )
        return 1 if bad else 0
    except NotReady as error:
        say(str(error))
        return 3
    except Usage as error:
        say(str(error))
        return 2
    except (Refused, ValueError, OSError) as error:
        say(str(error))
        return 1


if __name__ == "__main__":
    sys.exit(main())
