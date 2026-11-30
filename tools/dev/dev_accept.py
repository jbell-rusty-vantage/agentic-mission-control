"""`./dev accept <key>`: walk a specification's acceptance file, store its result (02, 5.11, 7.4).

    ./dev accept <key>   a specification's whole key: 02-code-organization-and-build-protocol
    ./dev accept all     every acceptance file present

It runs `tests/acceptance/test_<key>.py` with pytest and writes `evidence/acceptance/<key>.json`,
whatever the outcome: `key`, `commit`, `at`, `release`, `versions` and `criteria`, one for each
criterion the file declares in its `CRITERIA`, in order, each `pass`, `fail` or `not_built`. A
criterion that `tests/acceptance/built.toml` does not list is `not_built` and is not run; one
that it lists and the file has no test for, or whose test fails or is skipped, is `fail`. A
criterion's test is named `test_ac_<n>_...`. It exits 1 on any `fail` and 2 when it could not run.

The stack and its versions are not read yet: `./dev up` does not exist before MCB-5, so the versions
of PostgreSQL, the Temporal server and the contract are written as null, and no criterion is refused
for a stack that is down (BUILD-QUESTIONS.md of specification 02, entry 1).
"""

from __future__ import annotations

import ast
import datetime as dt
import json
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ACCEPTANCE = ROOT / "tests" / "acceptance"
BUILT = ACCEPTANCE / "built.toml"
EVIDENCE = ROOT / "evidence" / "acceptance"
RELEASE = ROOT / "src" / "mission_control" / "release.py"
# The pinned provider packages (02, 5.11). MCB-6 reads them from `[providers.*]` of
# `tools/quality/imports.toml`, which 7.3 first writes with the Deep Agents packages.
PROVIDER_PACKAGES = ("deepagents",)
TEST_NAME = re.compile(r"^test_ac_(\d+)(?:_|$)")


class CannotRun(Exception):
    pass


def declared_criteria(file: Path) -> list[str]:
    """The `CRITERIA` of an acceptance file, a literal tuple of ids, read without importing it."""
    name = file.relative_to(ROOT).as_posix()
    for node in ast.parse(file.read_text(encoding="utf-8")).body:
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1):
            continue
        target = node.targets[0]
        if isinstance(target, ast.Name) and target.id == "CRITERIA":
            try:
                value = ast.literal_eval(node.value)
            except ValueError as error:
                raise CannotRun(f"{name}: CRITERIA must be a literal tuple of ids") from error
            if isinstance(value, tuple) and all(isinstance(v, str) for v in value):
                return list(value)
            raise CannotRun(f"{name}: CRITERIA must be a tuple of ids such as 'AC-1'")
    raise CannotRun(f"{name} declares no CRITERIA")


def built_criteria(key: str) -> set[str]:
    if not BUILT.is_file():
        return set()
    try:
        data = tomllib.loads(BUILT.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as error:
        raise CannotRun(f"tests/acceptance/built.toml does not parse: {error}") from error
    listed = data.get(key, [])
    if not isinstance(listed, list) or not all(isinstance(c, str) for c in listed):
        raise CannotRun(f"tests/acceptance/built.toml: {key} must be a list of criterion ids")
    return set(listed)


def run_pytest(file: Path) -> dict[str, tuple[str, float]]:
    """Each criterion that has a test: its outcome and seconds, read from pytest's JUnit report."""
    uv = shutil.which("uv")
    if uv is None:
        raise CannotRun("uv is not on PATH; run `./dev setup`")
    with tempfile.TemporaryDirectory() as folder:
        report = Path(folder) / "junit.xml"
        done = subprocess.run(
            [uv, "run", "--no-sync", "pytest", "-p", "no:cacheprovider", f"--junitxml={report}",
             str(file.relative_to(ROOT))],
            cwd=ROOT,
            check=False,
        )  # fmt: skip
        if not report.is_file():
            raise CannotRun(f"pytest exited {done.returncode} and wrote no report")
        tree = ET.parse(report)  # pytest's own report, written just now
    found: dict[str, tuple[str, float]] = {}
    for case in tree.iter("testcase"):
        match = TEST_NAME.match(case.get("name", ""))
        if match is None:
            continue
        failed = any(child.tag in {"failure", "error", "skipped"} for child in case)
        criterion = f"AC-{match.group(1)}"
        seconds = float(case.get("time", "0"))
        outcome = "fail" if failed or found.get(criterion, ("pass",))[0] == "fail" else "pass"
        found[criterion] = (outcome, round(found.get(criterion, ("", 0.0))[1] + seconds, 3))
    return found


def git(*args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(ROOT), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def release() -> str:
    """`RELEASE` of `src/mission_control/release.py`, or `dev` before 01 writes that file."""
    if RELEASE.is_file():
        for node in ast.parse(RELEASE.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "RELEASE" for t in node.targets
            ):
                return str(ast.literal_eval(node.value))
    return "dev"


def versions() -> dict[str, object]:
    uv = shutil.which("uv") or "uv"
    python = subprocess.run(
        [
            uv,
            "run",
            "--no-sync",
            "python",
            "-c",
            "import platform; print(platform.python_version())",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    pinned = {p["name"]: p.get("version") for p in lock.get("package", [])}
    return {
        "python": python or None,
        "postgresql": None,
        "temporal_server": None,
        "contract": None,
        "providers": {name: pinned.get(name) for name in PROVIDER_PACKAGES},
    }


def acceptance_file(key: str) -> Path:
    """A key is written with hyphens and its file with underscores (02, 7.1): 01-architecture is
    tests/acceptance/test_01_architecture.py."""
    return ACCEPTANCE / f"test_{key.replace('-', '_')}.py"


def accept_one(key: str) -> int:
    file = acceptance_file(key)
    if not file.is_file():
        raise CannotRun(f"there is no acceptance file {file.relative_to(ROOT).as_posix()}")
    criteria = declared_criteria(file)
    built = built_criteria(key)
    unknown = built - set(criteria)
    if unknown:
        raise CannotRun(f"built.toml lists criteria the file does not declare: {sorted(unknown)}")
    ran = run_pytest(file) if built else {}
    results = []
    for criterion in criteria:
        if criterion not in built:
            results.append({"id": criterion, "outcome": "not_built", "seconds": 0})
            continue
        outcome, seconds = ran.get(criterion, ("fail", 0.0))
        results.append({"id": criterion, "outcome": outcome, "seconds": seconds})
    evidence = {
        "key": key,
        "commit": git("rev-parse", "HEAD"),
        "at": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "release": release(),
        "versions": versions(),
        "criteria": results,
    }
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    target = EVIDENCE / f"{key}.json"
    target.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8", newline="\n")
    failed = [r["id"] for r in results if r["outcome"] == "fail"]
    counts = {o: sum(r["outcome"] == o for r in results) for o in ("pass", "fail", "not_built")}
    tally = ", ".join(f"{n} {o.replace('_', ' ')}" for o, n in counts.items())
    print(
        f"dev: {key}: {tally}; wrote {target.relative_to(ROOT).as_posix()}",
        file=sys.stderr,
    )
    return 1 if failed else 0


def accept(key: str) -> int:
    keys = (
        sorted(p.stem.removeprefix("test_").replace("_", "-") for p in ACCEPTANCE.glob("test_*.py"))
        if key == "all"
        else [key]
    )
    if not keys:
        print("dev: there is no acceptance file under tests/acceptance/", file=sys.stderr)
        return 2
    code = 0
    for each in keys:
        try:
            code = max(code, accept_one(each))
        except CannotRun as error:
            print(f"dev: accept {each}: could not run: {error}", file=sys.stderr)
            code = 2
    return code
