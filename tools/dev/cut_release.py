"""`./dev cut release <release>`: a release cut (02, 9.6, 5.12, 7.4), in the repository's
environment.

    ./dev cut release 0.1.0 [--commit <H>]

1. Writes `RELEASE` into `src/mission_control/release.py`.
2. Writes the registry's snapshot at that release into `releases/<release>/registry.json` and
   copies it into `src/mission_control/shipped/registry.json`.
3. Writes `releases/<release>/release.toml`: `release`, `commit` (the head the gate's line 1
   noted, `--commit`, or HEAD), `cut_at` (RFC 3339, UTC) and the contract range of `release.py`
   (`contract_min`, `contract_below`, 01's A8).
4. Runs the `surfaces` rules on the new snapshot against every earlier release under `releases/`.

It exits 0 when the cut passes, 1 with one line for each violation of `surfaces` (which fails the
gate's line 5; the folder stays, and a gate run again overwrites it), and 2 when it could not run.
A release is `0.<step>.<n>` during the build (7.4). The commits of the cut are the gate's (A10,
lines 5 and 6).
"""

from __future__ import annotations

import argparse
import ast
import datetime as dt
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RELEASE_FILE = ROOT / "src" / "mission_control" / "release.py"
SHIPPED = ROOT / "src" / "mission_control" / "shipped" / "registry.json"
RELEASES = ROOT / "releases"
RELEASE_NAME = re.compile(r"^0\.[0-9]+\.[0-9]+$")
sys.path.append(str(ROOT / "tools" / "quality"))  # after the standard library: see _launch.py

from _enforcer import EnforcerError  # noqa: E402 (tools/quality is not a package)
from registry_snapshot import write_snapshot  # noqa: E402
from release_file import write_release  # noqa: E402 (the one writer of RELEASE)
from surfaces import check_snapshot  # noqa: E402


def read_range() -> tuple[str, str]:
    """`CONTRACT_MIN` and `CONTRACT_BELOW` of `release.py`, written `<major>.<minor>.<patch>`."""
    found: dict[str, str] = {}
    for node in ast.parse(RELEASE_FILE.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if name in ("CONTRACT_MIN", "CONTRACT_BELOW"):
                found[name] = ".".join(str(part) for part in ast.literal_eval(node.value))
    return found["CONTRACT_MIN"], found["CONTRACT_BELOW"]


def head_commit() -> str:
    done = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True, check=False
    )
    if done.returncode != 0:
        raise EnforcerError("git rev-parse HEAD failed")
    return done.stdout.strip()


def cut(release: str, commit: str | None) -> int:
    if not RELEASE_NAME.match(release):
        print(f"dev: cut release: {release!r} is not 0.<step>.<n> (02, 7.4)", file=sys.stderr)
        return 2
    try:
        commit = commit or head_commit()
        contract_min, contract_below = read_range()
        folder = RELEASES / release
        write_release(release)
        write_snapshot(folder / "registry.json", release)
        SHIPPED.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(folder / "registry.json", SHIPPED)
        cut_at = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        (folder / "release.toml").write_text(
            f'release = "{release}"\ncommit = "{commit}"\ncut_at = "{cut_at}"\n'
            f'contract_min = "{contract_min}"\ncontract_below = "{contract_below}"\n',
            encoding="utf-8",
            newline="\n",
        )
        where = f"releases/{release}/registry.json"
        violations = list(check_snapshot(ROOT, where, own=release))
    except (EnforcerError, OSError, KeyError, ValueError) as error:
        print(f"dev: cut release {release}: could not run: {error}", file=sys.stderr)
        return 2
    for violation in violations:
        print(violation.render("surfaces"))
    print(f"dev: cut release {release}: wrote releases/{release}/ and shipped/", file=sys.stderr)
    return 1 if violations else 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="./dev cut release")
    parser.add_argument("release", help="0.<step>.<n>")
    parser.add_argument("--commit", help="the head the gate's line 1 noted (default: HEAD)")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    return cut(args.release, args.commit)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
