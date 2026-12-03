"""`./dev gate <step> --issue MCB-<n>`: the step gate, A10 (02, A10, 6.4, 7.4, 9.4, 9.6).

    ./dev gate 1 --issue MCB-7

`--issue` is required: the gate's commits name the step's gate issue (A10), and `commits.trailers`
refuses a `Refs:` that is no id. Six lines, run in order from line 1 each time (a gate run again
starts at line 1; the rulings already written stand):

1. The head, H, is noted. `./dev check --step <n>` passes on H, and CI's three jobs are green on
   H (read with the GitHub CLI, `gh run list --commit H`).
2. `./dev sweep step-<n-1>` (A8): a hit, or a candidate ruled a defect, fails here.
3. The step's proof: `./dev up --fresh`, then `./dev accept all` with every criterion `pass`.
   Build step 1 runs no workflow, so it has no demanding workflow (9.1; FV-D174).
4. The gate's review: the brief (the sweep's candidates, what line 3 reported, the step's whole
   diff from `step-<n-1>` to H, and where the step's specifications are: `DEV_SPECS_DIR/mc/`) is
   written to `<ledger>/<side>/build/gate-<n>/brief-gate.md`, the ledger and the side found as
   `./dev review` finds them (7.5: `DEV_LEDGER_DIR`, `DEV_AGENT`); while `review-<H>.md` is missing
   there the gate stops with exit 3. Once it exists, a candidate with no ruling in
   `tools/quality/sweep-rulings.toml` fails.
5. `./dev cut release 0.<n>.<k>` (k: the cuts of the step already tagged, 0 at first) and the
   release commit R on top of H, with the release, the shipped snapshot, `releases/<release>/`,
   the rulings and the evidence, `Refs:` naming `--issue` (the step's gate issue).
6. R is tagged `step-<n>` in the clone; a second commit writes `dev` back into `release.py` and
   empties `shipped/`. Pushing the tag is John's.

Each line's outcome is written to `evidence/step-<n>/gate.json`, whether it passed or failed
("A gate records every line"): lines 1 to 4 each run whatever the others gave, and lines 5 and 6,
which cut and tag, run only when 1 to 4 passed (the step stays open). The outcomes of 1 to 5 are in
R; line 6's is in the commit that writes `dev` back. Exit 0 when the six pass, 1 when a line
failed, 3 while the review is missing and nothing failed, 2 when the gate could not run.
"""

from __future__ import annotations

import ast
import datetime as dt
import json
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(ROOT / "tools" / "quality"))  # after the standard library (_launch.py)

from _enforcer import EnforcerError  # noqa: E402 (the enforcers' folder is not a package)
from dev_accept import read_declared_criteria  # noqa: E402
from dev_review import ISSUE_ID, SECTION_LINK, ReviewError, read_settings  # noqa: E402
from release_file import write_release  # noqa: E402

RULINGS = "tools/quality/sweep-rulings.toml"
RELEASE_FILE = "src/mission_control/release.py"
SHIPPED = "src/mission_control/shipped"
CI_JOBS = ("check", "accept", "commits")
STEP_ONE_CRITERIA = {
    "00-canon-and-provenance": 4,
    "01-architecture": 14,
    "02-code-organization-and-build-protocol": 13,
}


@dataclass
class Line:
    line: int
    name: str
    outcome: str = "not_run"  # pass, fail, waiting, not_run
    detail: list[str] = field(default_factory=list)


@dataclass
class Gate:
    step: int
    issue: str
    head: str = ""
    lines: list[Line] = field(default_factory=list)


def run(*command: str, check: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(command), cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
        errors="replace", check=check,
    )  # fmt: skip


def dev(*args: str) -> subprocess.CompletedProcess[str]:
    return run(sys.executable, "-X", "utf8", str(ROOT / "tools" / "dev" / "dev_cli.py"), *args)


def git(*args: str) -> str:
    return run("git", *args, check=True).stdout.strip()


def tail(done: subprocess.CompletedProcess[str], most: int = 40) -> list[str]:
    return (done.stdout + done.stderr).splitlines()[-most:]


def candidate_changes(gate: Gate) -> list[str]:
    """Only gate-generated proof and the review's rulings may differ from H."""
    if git("rev-parse", "HEAD") != gate.head:
        return ["HEAD changed during the gate"]
    allowed = {RULINGS, f"evidence/step-{gate.step}/gate.json"}
    for suite in (ROOT / "tests/acceptance").glob("test_*.py"):
        key = suite.stem.removeprefix("test_").replace("_", "-")
        allowed.add(f"evidence/acceptance/{key}.json")
    status = run(
        "git",
        "status",
        "--porcelain=v1",
        "-z",
        "--no-renames",
        "--untracked-files=all",
        check=True,
    )
    return [
        f"changed outside gate evidence: {row[3:]}"
        for row in status.stdout.split("\0")
        if row and row[3:] not in allowed
    ]


def line_1(gate: Gate) -> tuple[str, list[str]]:
    gate.head = git("rev-parse", "HEAD")
    if changes := candidate_changes(gate):
        return "fail", changes
    checked = dev("check", "--step", str(gate.step))
    if checked.returncode != 0:
        return "fail", [
            f"./dev check --step {gate.step} exited {checked.returncode}",
            *tail(checked),
        ]
    if shutil.which("gh") is None:
        return "fail", ["CI's jobs on H cannot be read: the GitHub CLI `gh` is not on PATH"]
    runs = run(
        "gh",
        "run",
        "list",
        "--workflow",
        "ci.yml",
        "--commit",
        gate.head,
        "--limit",
        "1",
        "--json",
        "databaseId",
    )
    if runs.returncode != 0:
        return "fail", ["gh run list failed", *tail(runs)]
    run_ids = _latest_run(runs.stdout)
    if not run_ids:
        return "fail", [f"no CI run found for {gate.head}"]
    jobs = run("gh", "run", "view", *run_ids, "--json", "jobs")
    if jobs.returncode != 0:
        return "fail", ["gh run view failed", *tail(jobs)]
    names = {j["name"].split(" ")[0]: j.get("conclusion") for j in _jobs(jobs.stdout)}
    red = [job for job in CI_JOBS if names.get(job) != "success"]
    if red:
        return "fail", [f"CI on {gate.head[:12]}: not green: {', '.join(red)}"]
    return "pass", [
        f"H = {gate.head}; ./dev check --step {gate.step} passed; "
        f"CI run {run_ids[0]} passed check, accept and commits"
    ]


def _latest_run(text: str) -> list[str]:
    try:
        found = json.loads(text)
    except json.JSONDecodeError:
        return []
    return [str(found[0]["databaseId"])] if found and "databaseId" in found[0] else []


def _jobs(text: str) -> list[dict[str, str]]:
    try:
        return list(json.loads(text).get("jobs", []))
    except (json.JSONDecodeError, AttributeError):
        return []


def line_2(gate: Gate) -> tuple[str, list[str]]:
    swept = dev("sweep", f"step-{gate.step - 1}")
    # Every line the sweep printed on stdout, its hits and candidates: line 4 reads them all
    # (A8: the gate fails on a candidate with no ruling); its notes on stderr are not candidates.
    lines = swept.stdout.splitlines()
    return ("pass" if swept.returncode == 0 else "fail"), lines or tail(swept)


def line_3(gate: Gate) -> tuple[str, list[str]]:
    up = dev("up", "--fresh")
    if up.returncode != 0:
        return "fail", ["./dev up --fresh failed", *tail(up)]
    accepted = dev("accept", "all")
    if accepted.returncode != 0:
        return "fail", ["./dev accept all did not pass", *tail(accepted)]
    folder = ROOT / "evidence" / "acceptance"
    if gate.step == 1:
        return step_one_proof(folder, gate.head)
    evidence = sorted(folder.glob("*.json"))
    open_ones = [
        f"{e.stem}: {c['id']} {c['outcome']}"
        for e in evidence
        for c in json.loads(e.read_text(encoding="utf-8"))["criteria"]
        if c["outcome"] != "pass"
    ]
    if open_ones:
        return "fail", ["a gate needs every criterion pass", *open_ones]
    return "pass", ["every criterion pass; build step 1 runs no workflow (9.1)"]


def step_one_proof(folder: Path, head: str, *, all_suites: bool = True) -> tuple[str, list[str]]:
    problems = []
    expected_ids = {
        key: {f"AC-{i}" for i in range(1, count + 1)} for key, count in STEP_ONE_CRITERIA.items()
    }
    if all_suites:
        for suite in (ROOT / "tests/acceptance").glob("test_*.py"):
            key = suite.stem.removeprefix("test_").replace("_", "-")
            declared = read_declared_criteria(
                ast.parse(suite.read_text(encoding="utf-8")), suite.name
            )
            expected_ids.setdefault(key, set()).update(declared)
    for key, expected in expected_ids.items():
        path = folder / f"{key}.json"
        if not path.exists():
            problems.append(f"missing Step 1 acceptance report for {key}")
            continue
        report = json.loads(path.read_text(encoding="utf-8"))
        if report["commit"] != head or report["key"] != key:
            problems.append(f"{key}: expected acceptance evidence for {head}")
            continue
        criteria = report["criteria"]
        if not all_suites:
            criteria = [c for c in criteria if c["id"] in expected]
        actual = {c["id"] for c in criteria}
        if actual != expected or len(criteria) != len(expected):
            problems.append(f"{key}: expected one result for each declared acceptance criterion")
        for row in criteria:
            # 03 §18.3 assigns AC-16 to Step 4. Its report is still required.
            if (key, row["id"], row["outcome"]) == (
                "03-manifest-and-compiler",
                "AC-16",
                "not_built",
            ):
                continue
            if row["outcome"] != "pass":
                problems.append(f"{key}: {row['id']} {row['outcome']}")
    if problems:
        return "fail", problems
    return "pass", ["./dev accept all passed; all 31 Step 1 criteria passed on H"]


STEP_LINE = re.compile(r"^Step: (?P<step>[0-9]+)\b", re.MULTILINE)


def find_step_specifications(specs: Path, step: int) -> list[str]:
    """The keys of the step's specifications: of each issue under `issues/` whose line `Step: <n>`
    is the step, its folder's key and each specification its "Specification" part links (7.5)."""
    keys: set[str] = set()
    for issue in sorted((specs / "issues").glob("*/MCB-*.md")):
        text = issue.read_text(encoding="utf-8")
        found = STEP_LINE.search(text)
        if not found or int(found["step"]) != step:
            continue
        if (specs / "mc" / f"{issue.parent.name}.md").is_file():
            keys.add(issue.parent.name)
        flags = re.MULTILINE | re.DOTALL
        part = re.search(r"^## Specification\n(?P<body>.*?)(?=^## )", text, flags)
        keys |= {m["key"] for m in SECTION_LINK.finditer(part["body"] if part else "")}
    return sorted(keys)


def line_4(gate: Gate, candidates: list[str]) -> tuple[str, list[str]]:
    try:
        specs, ledger, side = read_settings()  # the ledger and side as `./dev review` finds them
    except ReviewError as error:
        return "fail", [f"the gate's brief has nowhere to go: {error}"]
    folder = ledger / side / "build" / f"gate-{gate.step}"
    folder.mkdir(parents=True, exist_ok=True)
    base = f"step-{gate.step - 1}"
    diff = git("diff", f"{base}..{gate.head}")
    proof = gate.lines[2]
    specifications = find_step_specifications(specs, gate.step)
    held = "\n\n".join(
        f"### {key}\n\n{(specs / 'mc' / f'{key}.md').read_text(encoding='utf-8')}"
        for key in specifications
        if (specs / "mc" / f"{key}.md").is_file()
    )
    brief = folder / "brief-gate.md"
    brief.write_text(
        f"# The gate of step {gate.step}: its review (02, A10 line 4)\n\n"
        f"Head H: `{gate.head}`. Base: `{base}`.\n\n"
        "Write one ruling for each candidate as a row of `tools/quality/sweep-rulings.toml` "
        "(5.8), list what the proof did not exercise, and write "
        f"`review-{gate.head}.md` beside this brief.\n\n"
        "## The sweep's candidates\n\n" + "\n".join(f"- {c}" for c in candidates or ["none"]) +
        f"\n\n## What line 3, the proof, reported ({proof.outcome})\n\n" +
        "\n".join(f"- {d}" for d in proof.detail or ["nothing"]) +
        "\n\n## The step's specifications\n\nThose of the step's issues (`Step: "
        f"{gate.step}`): " + ", ".join(specifications or ["none found"]) + "\n\n" + held +
        f"\n\n## The step's whole diff, `git diff {base}..H`\n\n```diff\n{diff}\n```\n",
        encoding="utf-8", newline="\n",
    )  # fmt: skip
    if not (folder / f"review-{gate.head}.md").is_file():
        return "waiting", [
            f"wrote {brief}; the gate's review file review-{gate.head}.md is missing"
        ]
    unruled = [c for c in candidates if "has no ruling" in c]
    if unruled:
        return "fail", ["a candidate with no ruling", *unruled]
    return "pass", [f"review-{gate.head}.md exists; every candidate is ruled"]


def line_5(gate: Gate) -> tuple[str, list[str]]:
    if changes := candidate_changes(gate):
        return "fail", changes
    tagged = [t for t in git("tag", "--list", f"step-{gate.step}").splitlines() if t]
    release = f"0.{gate.step}.{len(tagged)}"
    cut = dev("cut", "release", release, "--commit", gate.head)
    if cut.returncode != 0:
        return "fail", [f"./dev cut release {release} failed", *tail(cut)]
    # R holds the outcome of lines 1 to 5 (A10 line 5): line 5's is set before it is written.
    done = f"release {release} cut and committed on {gate.head[:12]}"
    gate.lines[4].outcome, gate.lines[4].detail = "pass", [done]
    write_evidence(gate)
    # Only the paths that exist: a gate whose sweep gave no candidate writes no rulings, and Git
    # refuses a pathspec that matches nothing.
    staged = ["releases", SHIPPED, RELEASE_FILE, RULINGS, f"evidence/step-{gate.step}"]
    if gate.step == 1:
        staged.extend(
            f"evidence/acceptance/{suite.stem.removeprefix('test_').replace('_', '-')}.json"
            for suite in (ROOT / "tests/acceptance").glob("test_*.py")
        )
    git("add", "--all", "--", *[p for p in staged if (ROOT / p).exists()])
    message = (
        f"gate: step {gate.step}, release {release}\n\n"
        f"Refs: {gate.issue}\nDecisions: FV-D175, SD-158\n"
    )
    committed = run("git", "commit", "--message", message)
    if committed.returncode != 0:
        return "fail", ["the release commit was refused", *tail(committed)]
    return "pass", [done]


def line_6(gate: Gate) -> tuple[str, list[str]]:
    release_commit = git("rev-parse", "HEAD")
    git("tag", f"step-{gate.step}", release_commit)
    write_release("dev")  # the one writer of `RELEASE` (release_file.py, standard library only)
    shutil.rmtree(ROOT / SHIPPED, ignore_errors=True)
    done = f"tagged step-{gate.step} on {release_commit[:12]}; dev written back"
    gate.lines[5].outcome, gate.lines[5].detail = "pass", [done]
    write_evidence(gate)  # line 6's outcome, in the commit that writes `dev` back
    git("add", "--all", "--", RELEASE_FILE, SHIPPED, f"evidence/step-{gate.step}")
    message = (
        f"gate: the release dev again after step {gate.step}\n\n"
        f"Refs: {gate.issue}\nDecisions: FV-D175\n"
    )
    committed = run("git", "commit", "--message", message)
    if committed.returncode != 0:
        return "fail", ["the commit back to dev was refused", *tail(committed)]
    return "pass", [done]


def write_evidence(gate: Gate) -> None:
    folder = ROOT / "evidence" / f"step-{gate.step}"
    folder.mkdir(parents=True, exist_ok=True)
    document = {
        "step": gate.step,
        "head": gate.head,
        "at": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "lines": [asdict(line) for line in gate.lines],
    }
    (folder / "gate.json").write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")


def gate(step: int, issue: str) -> int:
    state = Gate(step, issue)
    names = ("check and CI", "sweep", "proof", "review", "release cut", "tag")
    state.lines = [Line(n, name) for n, name in enumerate(names, start=1)]
    candidates: list[str] = []
    steps: list[Callable[[], tuple[str, list[str]]]] = [
        lambda: line_1(state),
        lambda: line_2(state),
        lambda: line_3(state),
        lambda: line_4(state, candidates),
        lambda: line_5(state),
        lambda: line_6(state),
    ]
    for record, act in zip(state.lines, steps, strict=True):
        if record.line >= 5 and any(line.outcome != "pass" for line in state.lines[:4]):
            break  # the cut and the tag need lines 1 to 4 passed; their outcome stays not_run
        try:
            record.outcome, record.detail = act()
        except (subprocess.CalledProcessError, EnforcerError) as error:
            record.outcome, record.detail = "fail", [str(error)]
        if record.line == 2:
            candidates[:] = [d for d in record.detail if " candidate " in d]
        print(f"gate {step}, line {record.line} ({record.name}): {record.outcome}", file=sys.stderr)
        for text in record.detail:
            print(f"  {text}", file=sys.stderr)
        if record.line >= 5 and record.outcome != "pass":
            break
    outcomes = [line.outcome for line in state.lines]
    if outcomes[4] != "pass" or outcomes[5] != "pass":  # else R and the dev commit hold them
        write_evidence(state)
    if "fail" in outcomes:
        return 1
    return 3 if "waiting" in outcomes else 0


def main(argv: list[str]) -> int:
    if (
        len(argv) != 3
        or not argv[0].isdigit()
        or argv[1] != "--issue"
        or not ISSUE_ID.match(argv[2])
    ):
        print("usage: ./dev gate <step> --issue MCB-<n>   (the step's gate issue)", file=sys.stderr)
        return 2
    return gate(int(argv[0]), argv[2])
