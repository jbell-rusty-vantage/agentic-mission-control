"""The `contract` enforcer: 01's contract check on the database `./dev up` built (02, 7.3; 01, 8).

    ./dev check contract

It needs the stack (`NEEDS_THE_STACK`), so neither `./dev check` nor the runner of the planted
violations runs it: 02's acceptance file does (AC-5), on the stack's database and on each planted
package of `tests/enforcers/contract/<rule>/` through `mc-db-contract prove --generated`. Its eight
rules are the contract check's, under 01's names; the check itself is the contract package's
`mc-db-contract check`, run here in the repository's environment with the admin URL of the stack's
`local.env`. Standard library only, as every enforcer.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

from _enforcer import Context, EnforcerError, Violation, run_enforcer

RULES = (
    "tenant_policies", "installation_tables", "no_write_grant", "exact_grants",
    "function_owner", "no_bypass", "tenant_key", "schema_owner",
)  # fmt: skip
LOCAL_ENV = Path("deployments") / "local" / ".generated" / "local.env"


def admin_url(root: Path) -> str:
    path = root / LOCAL_ENV
    if not path.is_file():
        raise EnforcerError(f"{LOCAL_ENV.as_posix()} is missing: the stack is not up; run ./dev up")
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("MC_DATABASE_URL_ADMIN="):
            return line.split("=", 1)[1].strip()
    raise EnforcerError(f"{LOCAL_ENV.as_posix()} holds no MC_DATABASE_URL_ADMIN")


def find_violations(context: Context) -> Iterator[Violation]:
    uv = shutil.which("uv")
    if uv is None:
        raise EnforcerError("uv is not on PATH: ./dev setup")
    done = subprocess.run(
        [uv, "run", "--no-sync", "mc-db-contract", "check", admin_url(context.root)],
        cwd=context.root, capture_output=True, text=True, encoding="utf-8", check=False,
    )  # fmt: skip
    if done.returncode not in (0, 1):
        raise EnforcerError(done.stderr.strip() or f"mc-db-contract check exited {done.returncode}")
    for line in done.stdout.splitlines():
        head, _, message = line.partition(": ")
        rule = head.removeprefix("contract.")
        name, _, what = message.partition(": ")
        if rule not in RULES or not what:
            raise EnforcerError(f"mc-db-contract check printed a line of no rule: {line}")
        yield Violation(rule=rule, path=name, message=what)
    if done.returncode == 1 and not done.stdout.strip():
        raise EnforcerError(done.stderr.strip() or "mc-db-contract check refused")


if __name__ == "__main__":
    sys.exit(run_enforcer("contract", RULES, find_violations))
