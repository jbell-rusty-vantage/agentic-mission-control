"""`./dev accept <key>`: walk a specification's acceptance file, store its result (02, 5.11, 7.4).

    ./dev accept <key>   a specification's whole key: 02-code-organization-and-build-protocol
    ./dev accept all     every acceptance file present

It walks `tests/acceptance/test_<key>.py`, the key's `-` written `_` (7.2, "An acceptance file"),
and writes `evidence/acceptance/<key>.json` whatever the outcome: `key`, `commit`, `at`, `release`,
`versions` and `criteria`, one for each criterion the file declares in its literal `CRITERIA`, in
order, each `pass`, `fail` or `not_built`, with `runs` when its walks noted the runs they drove and
the reads they made (`tests/acceptance/support/receipts.py`; the gate of step 3 reads them). A
criterion that `tests/acceptance/built.toml` does not list is `not_built`, and its test is not run.
One that it lists is `fail` when the file has no test for it, or when its test fails or is skipped.
A criterion's test is a function `test_ac_<n>_<words>`. It exits 1 on any `fail`, and 2 when it
could not run.

Every walk is made against the stack `./dev up` started (18.3), and holds the stack's claim while
it walks: `tools/dev/stack.py claim` takes it when it is free, and waits while another session
holds it, trying every 5 seconds, at most 30 minutes; after that wait it exits 2 naming the holder
and writes nothing. A claim it took it gives back after the walk, whatever the outcome, and says
on stderr when it takes it and when it gives it back; one this session held already stays (7.4,
15.2; 02's BUILD-QUESTIONS.md, entry 24). Then it reads the stack's versions with
`tools/dev/stack.py versions`: PostgreSQL's, the Temporal server's and the contract's. When the
stack does not answer it exits 2 and writes nothing (02's BUILD-QUESTIONS.md, entry 1).
"""

from __future__ import annotations

import ast
import datetime as dt
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

from toolchain import UV_MISSING, find_uv, run_git

ROOT = Path(__file__).resolve().parents[2]
ACCEPTANCE = ROOT / "tests" / "acceptance"
BUILT = ACCEPTANCE / "built.toml"
EVIDENCE = ROOT / "evidence" / "acceptance"
RELEASE = ROOT / "src" / "mission_control" / "release.py"
STACK = ROOT / "tools" / "dev" / "stack.py"
# The pinned provider packages (02, 5.11) are those `[providers.<p>].packages` of this file names.
TEST_NAME = re.compile(r"^test_ac_(\d+)_\w+$")
# What a walk says on stderr when it takes the stack's claim and when it gives it back.
CLAIM_TAKEN = "dev: took the local stack's claim for this walk"
CLAIM_GIVEN_BACK = "dev: gave back the local stack's claim"


class AcceptanceError(Exception):
    """The walk could not be made. `./dev accept` exits 2, prints this message and writes
    nothing."""


def find_acceptance_file(key: str) -> Path:
    return ACCEPTANCE / f"test_{key.replace('-', '_')}.py"


def read_declared_criteria(tree: ast.Module, name: str) -> list[str]:
    """The `CRITERIA` of an acceptance file, a literal tuple of ids, read without importing it."""
    for node in tree.body:
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1):
            continue
        target = node.targets[0]
        if isinstance(target, ast.Name) and target.id == "CRITERIA":
            try:
                value = ast.literal_eval(node.value)
            except ValueError as error:
                raise AcceptanceError(f"{name}: CRITERIA must be a literal tuple of ids") from error
            if isinstance(value, tuple) and all(isinstance(v, str) for v in value):
                return list(value)
            raise AcceptanceError(f"{name}: CRITERIA must be a tuple of ids such as 'AC-1'")
    raise AcceptanceError(f"{name} declares no CRITERIA")


def find_criterion_tests(tree: ast.Module) -> dict[str, list[str]]:
    """Each criterion and the names of the test functions that walk it."""
    found: dict[str, list[str]] = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and (match := TEST_NAME.match(node.name)):
            found.setdefault(f"AC-{match.group(1)}", []).append(node.name)
    return found


def read_built_criteria(key: str) -> set[str]:
    if not BUILT.is_file():
        return set()
    try:
        data = tomllib.loads(BUILT.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as error:
        raise AcceptanceError(f"tests/acceptance/built.toml does not parse: {error}") from error
    listed = data.get(key, [])
    if not isinstance(listed, list) or not all(isinstance(c, str) for c in listed):
        raise AcceptanceError(f"tests/acceptance/built.toml: {key} must be a list of criterion ids")
    return set(listed)


Receipts = dict[str, list[dict[str, object]]]


def run_tests(
    uv: str, file: Path, tests: list[str]
) -> tuple[dict[str, tuple[bool, float]], Receipts]:
    """Run the named tests of the file; each test's name, whether it passed, and its seconds; and
    the receipts its walks noted (`tests/acceptance/support/receipts.py`), by test."""
    relative = file.relative_to(ROOT).as_posix()
    with tempfile.TemporaryDirectory() as folder:
        report = Path(folder) / "junit.xml"
        noted = Path(folder) / "receipts.jsonl"
        done = subprocess.run(
            [uv, "run", "--no-sync", "pytest", "-p", "no:cacheprovider", f"--junitxml={report}",
             *(f"{relative}::{test}" for test in tests)],
            cwd=ROOT,
            check=False,
            env={**os.environ, "DEV_ACCEPT_RECEIPTS": str(noted)},
        )  # fmt: skip
        if not report.is_file():
            raise AcceptanceError(f"pytest exited {done.returncode} and wrote no report")
        tree = ET.parse(report)  # pytest's own report, written just now
        receipts: Receipts = {}
        if noted.is_file():
            for line in noted.read_text(encoding="utf-8").splitlines():
                row = json.loads(line)
                receipts.setdefault(str(row.pop("test")), []).append(row)
    results: dict[str, tuple[bool, float]] = {}
    for case in tree.iter("testcase"):
        failed = any(child.tag in {"failure", "error", "skipped"} for child in case)
        name = case.get("name", "").partition("[")[0]
        passed, seconds = results.get(name, (True, 0.0))
        results[name] = (passed and not failed, seconds + float(case.get("time", "0")))
    return results, receipts


def read_head_commit() -> str:
    commit = run_git("rev-parse", "HEAD")
    if commit is None:
        raise AcceptanceError(
            "git rev-parse HEAD failed\n  fix: run ./dev accept in a clone of the repository"
        )
    return commit


def read_release() -> str:
    """`RELEASE` of `src/mission_control/release.py`, or `dev` before 01 writes that file."""
    if RELEASE.is_file():
        for node in ast.parse(RELEASE.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "RELEASE" for t in node.targets
            ):
                return str(ast.literal_eval(node.value))
    return "dev"


def read_versions(uv: str) -> dict[str, object]:
    report_version = "import platform; print(platform.python_version())"
    python = subprocess.run(
        [uv, "run", "--no-sync", "python", "-c", report_version],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()  # fmt: skip
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    pinned = {p["name"]: p.get("version") for p in lock.get("package", [])}
    return {
        "python": python or None,
        **read_stack_versions(uv),
        "providers": {name: pinned.get(name) for name in read_provider_packages()},
    }


def read_provider_packages() -> list[str]:
    """Each provider package of `tools/quality/imports.toml`, by its name in `uv.lock`: the import
    name with `_` written `-` (`langchain_core` is `langchain-core`)."""
    # The `imports` enforcer's own reader of the file, which refuses what it refuses (5.3).
    sys.path.append(str(ROOT / "tools" / "quality"))  # after the standard library (_launch.py)
    from _enforcer import Context, EnforcerError
    from _tree import Tree
    from imports import read_lists

    try:
        lists = read_lists(Tree(Context(root=ROOT, base=None, step=None)))
    except EnforcerError as error:
        raise AcceptanceError(f"tools/quality/imports.toml cannot be read: {error}") from error
    names = [p for packages in lists.providers.values() for p in packages]
    # A package's name in uv.lock is its import name with `_` written `-`: true of the five
    # provider packages of 06's list (deepagents, langchain, langchain-core, langgraph,
    # langchain-openai); a package for which it is not true gives `null` here, and is seen.
    return sorted({name.replace("_", "-") for name in names})


def run_stack(uv: str, verb: str, *options: str) -> subprocess.CompletedProcess[str]:
    """An entry of `tools/dev/stack.py`, in the repository's environment."""
    return subprocess.run(
        [uv, "run", "--no-sync", "python", "-X", "utf8", str(STACK), verb, *options],
        cwd=ROOT, capture_output=True, text=True, check=False,
    )  # fmt: skip


def name_stack_failure(done: subprocess.CompletedProcess[str]) -> str:
    reason = done.stderr.strip().splitlines()[-1] if done.stderr.strip() else "no answer"
    return reason.removeprefix("dev: ")


def take_stack_claim(uv: str) -> str | None:
    """The stack's claim for the walk, waited for while another session holds it. Its whole text
    when this walk took it, and so gives it back; None when this session held it already."""
    done = run_stack(uv, "claim")
    if done.returncode != 0:
        raise AcceptanceError(
            f"the local stack is not this session's ({name_stack_failure(done)})"
            "\n  fix: wait for the walk of the session that claims it, or remove its claim when"
            " that session is gone"
        )
    answer = json.loads(done.stdout)
    if not answer["taken"]:
        return None
    print(CLAIM_TAKEN, file=sys.stderr)
    return str(answer["text"])


def give_back_stack_claim(uv: str, text: str) -> None:
    done = run_stack(uv, "give-back", "--text", text)
    if done.returncode != 0:
        print(f"dev: the claim was not given back: {name_stack_failure(done)}", file=sys.stderr)
        return
    print(CLAIM_GIVEN_BACK, file=sys.stderr)


def read_stack_versions(uv: str) -> dict[str, object]:
    """PostgreSQL's, the Temporal server's and the contract's versions, from the running stack.

    The stack answers when `stack.py versions` does: no other session holds its claim, PostgreSQL
    takes the admin login, Temporal answers, the custody bucket answers a signed HeadBucket.
    Otherwise the walk is not made."""
    done = run_stack(uv, "versions")
    if done.returncode != 0:
        raise AcceptanceError(
            f"the local stack does not answer for this session ({name_stack_failure(done)})"
            "\n  fix: ./dev up, or wait for the walk of the session that claims it"
        )
    versions = json.loads(done.stdout)
    return {key: versions.get(key) for key in ("postgresql", "temporal_server", "contract")}


def accept_one(key: str) -> int:
    file = find_acceptance_file(key)
    name = file.relative_to(ROOT).as_posix()
    if not file.is_file():
        raise AcceptanceError(f"there is no acceptance file {name}")
    uv = find_uv()
    if uv is None:
        raise AcceptanceError(UV_MISSING)
    tree = ast.parse(file.read_text(encoding="utf-8"))
    criteria = read_declared_criteria(tree, name)
    built = read_built_criteria(key)
    unknown = built - set(criteria)
    if unknown:
        raise AcceptanceError(
            f"built.toml lists criteria {name} does not declare: {sorted(unknown)}"
        )
    tests = find_criterion_tests(tree)
    selected = [
        test for criterion in criteria if criterion in built for test in tests.get(criterion, [])
    ]
    taken = take_stack_claim(uv)
    try:
        versions = read_versions(uv)  # first: a stack that is down stops the walk before it writes
        ran, receipts = run_tests(uv, file, selected) if selected else ({}, {})
    finally:
        if taken is not None:
            give_back_stack_claim(uv, taken)
    results = []
    for criterion in criteria:
        if criterion not in built:
            results.append({"id": criterion, "outcome": "not_built", "seconds": 0})
            continue
        own = [ran.get(test, (False, 0.0)) for test in tests.get(criterion, [])]
        passed = bool(own) and all(ok for ok, _ in own)
        seconds = round(sum(s for _, s in own), 3)
        row: dict[str, object] = {
            "id": criterion,
            "outcome": "pass" if passed else "fail",
            "seconds": seconds,
        }
        if runs := [r for test in tests.get(criterion, []) for r in receipts.get(test, [])]:
            row["runs"] = runs  # what the walk drove and read back (receipts.py)
        results.append(row)
    evidence = {
        "key": key,
        "commit": read_head_commit(),
        "at": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "release": read_release(),
        "versions": versions,
        "criteria": results,
    }
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    target = EVIDENCE / f"{key}.json"
    target.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8", newline="\n")
    counts = {o: sum(r["outcome"] == o for r in results) for o in ("pass", "fail", "not_built")}
    tally = ", ".join(f"{n} {o.replace('_', ' ')}" for o, n in counts.items())
    print(f"dev: {key}: {tally}; wrote {target.relative_to(ROOT).as_posix()}", file=sys.stderr)
    return 1 if counts["fail"] else 0


def accept(key: str) -> int:
    if key == "all":
        files = sorted(ACCEPTANCE.glob("test_*.py"))
        keys = [p.stem.removeprefix("test_").replace("_", "-") for p in files]
    else:
        keys = [key]
    if not keys:
        print("dev: there is no acceptance file under tests/acceptance/", file=sys.stderr)
        return 2
    code = 0
    for each in keys:
        try:
            code = max(code, accept_one(each))
        except AcceptanceError as error:
            print(f"dev: accept {each}: could not run: {error}", file=sys.stderr)
            code = 2
    return code
