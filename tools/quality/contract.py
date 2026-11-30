"""The `contract` enforcer: 01's contract check on the database `./dev up` built (02, 7.3; 01, 8).

    ./dev check contract [--root P]

It needs the stack (`NEEDS_THE_STACK`), so neither `./dev check` nor the runner of the planted
violations runs it: 02's acceptance file does (AC-5), on the stack's database and on each planted
package of `tests/enforcers/contract/<rule>/` through `mc-db-contract prove --generated`. Its eight
rules are the contract check's, under 01's names; the check itself is the contract package's
`mc-db-contract check`, run in this repository's environment from the root, with no database
named: the tool then checks the database of the root's stack, which belongs to the working tree
that has `main` checked out (a Git worktree finds that tree's `local.env`), against the
declarations of the root's `packages/mission-control-db-contract/`. Standard library only, as
every enforcer.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

from _enforcer import Context, EnforcerError, Violation, run_enforcer

# The contract check's rules (the package's `check.RULES`); AC-5 holds the two equal.
RULES = (
    "tenant_policies", "installation_tables", "no_write_grant", "exact_grants",
    "function_owner", "no_bypass", "tenant_key", "schema_owner",
)  # fmt: skip
REPOSITORY = Path(__file__).resolve().parents[2]
PACKAGE = Path("packages") / "mission-control-db-contract"


def find_violations(context: Context) -> Iterator[Violation]:
    uv = shutil.which("uv")
    if uv is None:
        raise EnforcerError("uv is not on PATH: ./dev setup")
    package = context.root / PACKAGE
    if not (package / "declarations.toml").is_file():
        raise EnforcerError(f"{PACKAGE.as_posix()}/declarations.toml is missing under the root")
    done = subprocess.run(
        [uv, "run", "--no-sync", "--project", str(REPOSITORY), "mc-db-contract", "check",
         "--root", str(package)],
        cwd=context.root, capture_output=True, text=True, encoding="utf-8", check=False,
    )  # fmt: skip
    if done.returncode not in (0, 1):
        raise EnforcerError(done.stderr.strip() or f"mc-db-contract check exited {done.returncode}")
    if done.returncode == 1 and not done.stdout.strip():
        raise EnforcerError(done.stderr.strip() or "mc-db-contract check refused")
    for line in done.stdout.splitlines():
        head, _, message = line.partition(": ")
        rule = head.removeprefix("contract.")
        name, _, what = message.partition(": ")
        if rule not in RULES or not what:
            raise EnforcerError(f"mc-db-contract check printed a line of no rule: {line}")
        yield Violation(rule=rule, path=name, message=what)


if __name__ == "__main__":
    sys.exit(run_enforcer("contract", RULES, find_violations))
