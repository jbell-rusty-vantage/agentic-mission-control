"""`./dev check`: every rule that needs nothing, and their planted violations (02, 7.4).

    ./dev check [<enforcer>] [--root <path>] [--base <commit>] [--step <n>] [--report <file>]

With no enforcer named it runs every enforcer of `tools/quality/` (each file whose name does not
start with `_`) on the root, then, in this repository, the runner of the planted violations
(`tests/enforcers/test_enforcers_fire.py`), every table of cases (`tests/tables/**/test_*_table.py`)
and every file of `tests/checks/`, as far as they exist. It takes no network and no stack. It prints
one line for each violation and nothing when all pass; it exits 0, 1 with any violation or failed
test, and 2 when something could not run. `--report` also writes the outcome of each part as JSON.

It refuses to run in a clone whose `pre-commit` and `commit-msg` hooks are not installed, unless the
variable `CI` is set: `./dev setup` installs them (R-02-37).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from dev_setup import missing_required_hooks

ROOT = Path(__file__).resolve().parents[2]
ENFORCERS = ROOT / "tools" / "quality"
RUNNER = "tests/enforcers/test_enforcers_fire.py"


@dataclass
class Outcome:
    part: str
    exit: int
    lines: list[str] = field(default_factory=list)


def enforcers() -> list[str]:
    return sorted(p.stem for p in ENFORCERS.glob("*.py") if not p.name.startswith("_"))


def run_enforcer(name: str, root: Path, base: str | None, step: int | None) -> Outcome:
    command = [sys.executable, "-X", "utf8", str(ENFORCERS / f"{name}.py"), "--root", str(root)]
    if base is not None:
        command += ["--base", base]
    if step is not None:
        command += ["--step", str(step)]
    done = subprocess.run(
        command, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False
    )
    if done.stderr:
        sys.stderr.write(done.stderr)
    return Outcome(name, done.returncode, done.stdout.splitlines())


def test_files() -> list[str]:
    found = [RUNNER] if (ROOT / RUNNER).is_file() else []
    found += sorted(
        str(p.relative_to(ROOT).as_posix()) for p in ROOT.glob("tests/tables/**/test_*_table.py")
    )
    found += sorted(
        str(p.relative_to(ROOT).as_posix()) for p in ROOT.glob("tests/checks/test_*.py")
    )
    return found


def run_tests(files: list[str]) -> Outcome:
    """The runner, the tables and the checks, in one pytest run; their output only on a failure."""
    uv = shutil.which("uv")
    if uv is None:
        return Outcome("tests", 2, ["dev: uv is not on PATH; `./dev setup` needs it"])
    done = subprocess.run(
        [uv, "run", "--no-sync", "pytest", "-q", "-p", "no:cacheprovider", *files],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if done.returncode == 0:
        return Outcome("tests", 0)
    # pytest: 1 is a failed test; any other code is a run that could not be made.
    return Outcome(
        "tests", 1 if done.returncode == 1 else 2, (done.stdout + done.stderr).splitlines()
    )


def check(
    enforcer: str | None, root: Path, base: str | None, step: int | None, report: Path | None
) -> int:
    missing = missing_required_hooks()
    if missing:
        print(
            f"dev: the Git hooks {', '.join(missing)} are not installed in this clone, so a commit "
            "would not run `./dev check`\n  fix: ./dev setup",
            file=sys.stderr,
        )
        return 2
    known = enforcers()
    if enforcer is not None and enforcer not in known:
        print(
            f"dev: no enforcer {enforcer!r}; the enforcers are {', '.join(known)}", file=sys.stderr
        )
        return 2
    outcomes = [
        run_enforcer(name, root, base, step) for name in ([enforcer] if enforcer else known)
    ]
    if enforcer is None:
        outcomes.append(run_tests(test_files()))
    for outcome in outcomes:
        for line in outcome.lines:
            print(line)
    code = max((outcome.exit for outcome in outcomes), default=0)
    code = code if code in (0, 1) else 2
    if report is not None:
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(
            json.dumps(
                {
                    "root": str(root),
                    "base": base,
                    "step": step,
                    "exit": code,
                    "parts": [asdict(o) for o in outcomes],
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    return code
