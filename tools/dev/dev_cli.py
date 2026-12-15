#!/usr/bin/env python3
"""./dev: the one entry point of the build protocol in this repository (specification 02, 7.4).

Not the service CLI: ``missionctl`` stays the product surface. Every input is a flag, ``--help``
everywhere, JSON on stdout where a result is data, typed exit codes, and an error names the fix.
Standard library only, so ``./dev setup``, ``./dev status`` and ``./dev doctor`` run before
``uv sync``. The code behind it lives in ``tools/dev/``; ``dev`` and ``dev.ps1`` are its shims.

  ./dev setup                          install every pinned tool and the Git hooks, once in a clone
  ./dev check [ENFORCER] [--root P] [--base C] [--step N] [--report F]
                                       every rule that needs nothing, and their planted violations
  ./dev check commits [RANGE] [--message-file F]
                                       the trailers of a range or of one message
  ./dev accept KEY|all                 walk a specification's acceptance file; store its result
  ./dev review ISSUE                   the three review briefs of a major commit, in the ledger
  ./dev sweep BASE                     the workaround sweep (A8) over the files of BASE..HEAD
  ./dev cut release RELEASE            a release cut (9.6): releases/RELEASE/, shipped/, release.py
  ./dev gate STEP --issue MCB-N        the step gate (A10): six lines; exit 3 while its review waits
  ./dev docs [--check] [--snapshot]    the generated documents, and the registry's snapshot
  ./dev disposable up|status|proof|down  isolated scripted recovery in a dedicated clone
  ./dev sdk-fixture serve|seed|submit|approve-start|verify|compare  exercise the research catalog
  ./dev context GH-N|MCB-N             a mapped issue's goal, acceptance and governing answers
  ./dev aieng profile|temporal|db|artifact  AI Engineer's cloud targets, read-only
  ./dev up [--fresh] [--seed DIR] | down
                                       the local stack (deployments/local/compose.yaml), installed;
                                       --seed: api and work on a seed folder (the scripted model)
  ./dev restart PROCESS [--set K=V]    one process of the stack again, with settings of its own
  ./dev agent NAME                     an agent's credential and missionctl profile (MCP, the API)
  ./dev send MANIFEST [--input N=V]... check, submit, approve as the owner, start a run
  ./dev watch RUN_ID [--timeout S]     follow a run to its end, one JSON line per change
  ./dev record RUN_ID [--kind K]...    a run's record entries: kind, address, state, body hash
  ./dev evidence RUN_ID [--out DIR] | --check DIR
                                       a run's outputs reopened by hash, its transcript, a receipt
  ./dev cut schema VERSION [--specification KEY]...
                                       a schema cut: mc-db-contract cut VERSION
  ./dev canon pull                     the canon into canon/ from DEV_CANON_DIR, and what derives
  ./dev canon adopt [--why T] [--dry-run]  record new names in canon-local.toml (docs/CHECKS.md)
  ./dev canon owed                     the names of canon-local.toml owed to a canon change
  ./dev why ID | --page PATH           the row an id names, from DEV_SPECS_DIR (tools/canon/why.py)
  ./dev search WORDS [--limit N]       the documents and the canon's rows (tools/search/search.py)
  ./dev status                         orient in one call: branch, ahead, dirty, hooks, the stack
  ./dev doctor                         read-only readiness; each failure prints its fix
  ./dev planes list|show P            the data-plane registry tools/dev/planes.toml (no network)
  ./dev db status|schema|query --plane P   read-only database sessions (tools/dev/planes.py)

Exit codes: 0 ok, 1 a check failed (for a run: a refusal, or a run that did not end completed and
accepted), 2 usage error or a check that could not run, 3 the environment is not ready (the stack
does not answer), 4 refused by policy (`./dev db`).

Drive one scripted workflow run at no cost, start to end (features/spine.md maps every step):
  ./dev up --seed tests/tables/compiler/fixtures/seed_f0
  ./dev send tests/tables/compiler/fixtures/manifests/f0.yaml --input topic="agent SDKs"
  ./dev watch RUN_ID          then   ./dev evidence RUN_ID
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

from dev_accept import accept
from dev_check import run_check
from dev_docs import docs
from dev_gate import main as gate_main
from dev_review import review
from dev_setup import read_installed_hooks, set_up
from dev_sweep import main as sweep_main
from runner_arguments import run_parser, stack_parser
from toolchain import run_git
from toolchain import run_in_environment as run_script_in_environment

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hooks"))
from commit_owed import LedgerError, find_ledger

ROOT = Path(__file__).resolve().parents[2]
PULL = ROOT / "tools" / "canon" / "pull.py"
CANON_LOCAL = ROOT / "tools" / "dev" / "canon_local.py"
WHY = ROOT / "tools" / "canon" / "why.py"
SEARCH = ROOT / "tools" / "search" / "search.py"
PLANES = ROOT / "tools" / "dev" / "planes.py"
ENTRYPOINTS = ["AGENTS.md", "docs/BUILD.md", "docs/HANDOFF.md"]
STACK = ROOT / "tools" / "dev" / "stack.py"
RUNS = ROOT / "tools" / "dev" / "runs.py"
CLAIM = "stack-claim.md"
CUT_RELEASE = ROOT / "tools" / "dev" / "cut_release.py"
STACK_COMMANDS = {
    "up": "up [--fresh] [--seed DIR]: the local stack from deployments/local/compose.yaml, then"
    " the install",
    "down": "stop the local stack; its volumes stay",
    "restart": "restart PROCESS [--set KEY=VALUE]...: one process again",
    "publisher": "publisher NAME --catalog-item KIND:ITEM: mint a scoped publisher",
    "agent": "agent NAME [--tool-profile composer|watcher|operator]: an agent's credential and"
    " missionctl profile, for MCP or the API; a profile scopes it to one role's tools",
}
# The run and evidence runners (tools/dev/runs.py): clients of the API, as missionctl is.
RUN_COMMANDS = {
    "send": "send MANIFEST [--input NAME=VALUE]...: check, submit, approve as the owner, start",
    "watch": "watch RUN_ID: follow a run to its end; exit 0 when completed and accepted",
    "record": "record RUN_ID [--kind KIND]...: a run's record entries, paged",
    "evidence": "evidence RUN_ID [--out DIR] | --check DIR: outputs by hash, transcript, receipt",
}
# The four processes of `./dev up` and the setting of each one's health address (stack.py's).
PROCESS_BINDS = {
    "api": "MC_API_BIND",
    "scheduler": "MC_SCHEDULER_HEALTH_BIND",
    "work": "MC_WORK_HEALTH_BIND",
    "ingress": "MC_INGRESS_BIND",
}


def read_git(*args: str) -> str:
    """Git's output, or "" when Git failed: what `status` reports as unknown."""
    return run_git(*args) or ""


def emit(data: object) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def fail(message: str, fix: str, code: int = 2) -> int:
    print(f"dev: {message}\n  fix: {fix}", file=sys.stderr)
    return code


def run(command: list[str], env: dict[str, str] | None = None) -> int:
    print(f"$ {' '.join(command)}", file=sys.stderr, flush=True)
    return subprocess.run(command, cwd=ROOT, check=False, env=env).returncode


# ------------------------------------------------------------------------------------- status


def status() -> int:
    upstream = read_git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    ahead = behind = None
    if upstream:
        counts = read_git("rev-list", "--left-right", "--count", f"{upstream}...HEAD").split()
        if len(counts) == 2:
            behind, ahead = int(counts[0]), int(counts[1])
    porcelain = [line for line in read_git("status", "--porcelain").splitlines() if line]
    hooks = read_installed_hooks()
    stack = read_stack()
    hints = []
    if not stack["up"]:
        hints.append("checkout stack not ready. Inspect ./dev up --help before any installation")
    if ahead:
        hints.append(f"{ahead} commit(s) not pushed to {upstream}")
    if not all(hooks.values()):
        hints.append("a Git hook is missing: run `./dev setup`")
    emit(
        {
            "repo": "mission-control",
            "branch": read_git("branch", "--show-current"),
            "head": read_git("log", "-1", "--format=%h %s"),
            "upstream": upstream or None,
            "ahead": ahead,
            "behind": behind,
            "modified": sum(1 for line in porcelain if not line.startswith("??")),
            "untracked": sum(1 for line in porcelain if line.startswith("??")),
            "hooks": hooks,
            "stack": stack,
            "entrypoints": ENTRYPOINTS,
            "hints": hints,
        }
    )
    return 0


def find_generated() -> Path:
    """The stack's generated files: they belong to the working tree that has `main` checked out
    (7.4; the contract package's `find_stack_tree`, which needs the environment), so `./dev
    status` in a `wt/<issue>` worktree reads the main tree's. This tree's, when Git names none."""
    tree = ROOT
    for block in read_git("worktree", "list", "--porcelain").split("\n\n"):
        lines = block.splitlines()
        if "branch refs/heads/main" in lines and lines and lines[0].startswith("worktree "):
            tree = Path(lines[0].removeprefix("worktree "))
            break
    return tree / "deployments" / "local" / ".generated"


def read_stack() -> dict[str, object]:
    """The local stack, with the standard library only: whether `./dev up` has written its
    settings, each process's health answer, the API's address and who holds the claim."""
    local_env = find_generated() / "local.env"
    if not local_env.is_file():
        return {"up": False, "settings": None, "processes": {}, "api": None, "claim": read_claim()}
    settings = {}
    for line in local_env.read_text(encoding="utf-8").splitlines():
        key, equals, value = line.partition("=")
        if equals and not key.startswith("#"):
            settings[key.strip()] = value.strip()
    processes = {
        name: "up" if answers(settings.get(bind, "")) else "down"
        for name, bind in PROCESS_BINDS.items()
    }
    return {
        "up": all(state == "up" for state in processes.values()),
        "seed": {name: seed for name, seed in read_seeds().items() if processes[name] == "up"},
        "settings": (
            local_env.relative_to(ROOT).as_posix()
            if local_env.is_relative_to(ROOT)
            else local_env.as_posix()
        ),
        "processes": processes,
        "api": settings.get("MC_API_URL"),
        "installation": settings.get("MC_INSTALLATION"),
        "claim": read_claim(),
    }


def read_seeds() -> dict[str, str]:
    """The seed folder api and work read, as `./dev up --seed` or `./dev restart` started them
    (stack.py's `processes.json`): "shipped" is the release's own seed, whose scripted model has
    no script for a fixture's stages."""
    path = find_generated() / "processes.json"
    try:
        held = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except ValueError:
        return {}
    return {name: str(held[name].get("seed")) for name in ("api", "work") if name in held}


def answers(bind: str) -> bool:
    """A process's `/healthz` answers 200 within two seconds, as stack.py waits for it."""
    if not bind:
        return False
    try:
        with urllib.request.urlopen(f"http://{bind}/healthz", timeout=2) as reply:
            return bool(reply.status == 200)
    except (urllib.error.URLError, OSError, ValueError):
        return False


def read_claim() -> str | None:
    """The working tree that holds the stack's claim (stack.py's `stack-claim.md` in the ledger the
    hooks' `find_ledger` finds), or None."""
    try:
        ledger = find_ledger(ROOT)
    except LedgerError:
        return None
    claim = None if ledger is None else ledger / CLAIM
    if claim is None or not claim.is_file():
        return None
    for line in claim.read_text(encoding="utf-8").splitlines():
        if line.startswith("Working tree: "):
            return line.removeprefix("Working tree: ").strip()
    return None  # a claim still being written names no tree yet (stack.py's read_claim)


# ------------------------------------------------------------------------------------- doctor


def doctor() -> int:
    checks: list[dict[str, object]] = []

    def add_result(name: str, ok: bool, detail: str, fix: str) -> None:
        checks.append({"name": name, "ok": ok, "detail": detail, "fix": None if ok else fix})

    for tool, fix in (
        ("git", "install Git for Windows"),
        ("uv", "install uv: https://docs.astral.sh/uv/"),
        ("docker", "install Docker Desktop; only the runtime stack needs it"),
    ):
        found = shutil.which(tool)
        add_result(tool, found is not None, found or "not on PATH", fix)
    add_result(
        "python",
        sys.version_info >= (3, 12),
        sys.version.split()[0],
        "use Python 3.12 or newer (uv python install)",
    )
    venv = ROOT / ".venv"
    add_result("venv", venv.is_dir(), ".venv present" if venv.is_dir() else "absent", "./dev setup")
    env_file = ROOT / ".env"
    add_result(
        ".env",
        True,  # the scripted stack needs no value of it; only a vendor run or a remote plane does
        "present (values not read)"
        if env_file.is_file()
        else "absent: the scripted stack needs none; a vendor run or a remote plane does"
        " (copy .env.example)",
        "copy .env.example to .env and fill in the values you need",
    )
    for hook, ok in read_installed_hooks().items():
        add_result(f"hook {hook}", ok, "installed" if ok else "missing", "./dev setup")
    if shutil.which("docker"):
        try:
            daemon = subprocess.run(
                ["docker", "info", "--format", "{{.ServerVersion}}"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            ok, detail = daemon.returncode == 0, daemon.stdout.strip() or "daemon not reachable"
        except subprocess.TimeoutExpired:
            ok, detail = False, "docker info timed out"
        add_result(
            "docker daemon", ok, detail, "start Docker Desktop (only the runtime stack needs it)"
        )
    failed = [c for c in checks if not c["ok"] and c["name"] not in ("docker", "docker daemon")]
    emit({"ok": not failed, "checks": checks})
    return 3 if failed else 0


# --------------------------------------------------------------------- the canon and planes


def canon(args: list[str]) -> int:
    """`./dev canon pull` (00's A3), and `./dev canon adopt|owed`, the local addendum
    `canon-local.toml` (docs/CHECKS.md), in the repository's environment (the canon is YAML)."""
    if args and args[0] == "pull":
        return run_in_environment([str(PULL), *args[1:]])
    if args and args[0] in ("adopt", "owed"):
        return run_in_environment([str(CANON_LOCAL), *args])
    return fail(
        "usage: ./dev canon pull | adopt [--why TEXT] [--dry-run] | owed",
        './dev canon adopt --why "<what the new names are for>", or ./dev canon pull',
    )


def why(args: list[str]) -> int:
    """`./dev why <id>` and `./dev why --page <path>`: 00's A4, standard library only."""
    command = [sys.executable, "-X", "utf8", str(WHY), *args]
    return subprocess.run(command, cwd=ROOT, check=False).returncode


def planes(group: str, args: list[str]) -> int:
    """`planes` runs here (standard library); `db` needs psycopg, so it runs through `uv run`
    unless this interpreter already has it. Credentials resolve inside planes.py, never here."""
    command = [sys.executable, "-X", "utf8", str(PLANES), group, *args]
    if group == "db":
        try:
            import psycopg  # noqa: F401
        except ImportError:
            if not shutil.which("uv"):
                return fail(
                    "`./dev db` needs psycopg from the repository environment", "./dev setup", 3
                )
            command = ["uv", "run", "--no-sync", "python", "-X", "utf8", str(PLANES), group, *args]
    return subprocess.run(command, cwd=ROOT, check=False).returncode


# ------------------------------------------------------------------- the stack and the cut


def run_in_environment(args: list[str]) -> int:
    """Run a Python entry of the repository's environment (`uv run`): the stack and the cut need
    psycopg, temporalio, botocore and the contract package, which the standard library lacks."""
    done = run_script_in_environment(*args)
    if done is None:
        return fail("this command needs the repository environment", "./dev setup", 3)
    return done


# --------------------------------------------------------------------------------------- main


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    parser = argparse.ArgumentParser(
        prog="./dev", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")
    sub.add_parser(
        "status", help="orient in one call (JSON): the tree, the hooks and the local stack",
        description="Example: ./dev status",
    )  # fmt: skip
    sub.add_parser(
        "doctor", help="read-only readiness (JSON); each failure names its fix",
        description="Example: ./dev doctor",
    )  # fmt: skip
    sub.add_parser(
        "setup",
        help="install every pinned tool (uv sync) and the Git hooks (prek install), once",
        description="Example: ./dev setup",
    )
    p_check = sub.add_parser(
        "check",
        help="every rule that needs nothing, and the runner of their planted violations",
        description="Examples: ./dev check   ./dev check waiting --base HEAD~1",
    )
    p_check.add_argument(
        "enforcer", nargs="?", help="one enforcer of tools/quality/, such as waiting"
    )
    p_check.add_argument("range", nargs="?", help="commits only: the commits to check")
    p_check.add_argument("--root", type=Path, default=ROOT, help="the tree to check")
    p_check.add_argument("--base", help="the commit to compare with (default: HEAD)")
    p_check.add_argument("--step", type=int, help="the step of a gate (waiting.due)")
    p_check.add_argument("--report", type=Path, help="also write each part's outcome as JSON")
    p_check.add_argument("--message-file", help="commits only: one message (the commit-msg hook)")
    keys = sorted(
        path.stem.removeprefix("test_").replace("_", "-")
        for path in (ROOT / "tests" / "acceptance").glob("test_*.py")
    )
    p_accept = sub.add_parser(
        "accept",
        help="walk tests/acceptance/test_KEY.py and write evidence/acceptance/KEY.json",
        description="Walks the built criteria (tests/acceptance/built.toml) on the running stack,"
        " under its claim, and writes evidence/acceptance/KEY.json, a tracked file, whatever the"
        " outcome. Example: ./dev accept 04-launch",
    )
    p_accept.add_argument("key", help="all, or one of: " + ", ".join(keys))
    context = sub.add_parser("context", help="read an issue, its acceptance and governing answers")
    context.add_argument("issue", help="GH-n, MCB-n or a historical OVE-n from DEV_SPECS_DIR")
    sub.add_parser("aieng", help="inspect the AI Engineer cloud profile", add_help=False)
    p_review = sub.add_parser(
        "review",
        help="write the review briefs of a major commit into the ledger (A9, step 2)",
        description="Example: ./dev review MCB-6   (needs DEV_SPECS_DIR and DEV_AGENT)",
    )
    p_review.add_argument("issue", help="GH-n, MCB-n or a historical OVE-n")
    p_docs = sub.add_parser(
        "docs",
        help="write the generated documents and the registry's snapshot",
        description="Examples: ./dev docs   ./dev docs --check   ./dev docs --snapshot",
    )
    p_docs.add_argument("--check", action="store_true", help="the documents enforcer only")
    p_docs.add_argument("--snapshot", action="store_true", help="the registry's snapshot only")
    p_docs.add_argument("--root", type=Path, default=ROOT, help="the tree to write (00's walks)")
    sub.add_parser(
        "canon",
        help="canon pull | adopt | owed: the canon from DEV_CANON_DIR; canon-local.toml's names",
        add_help=False,
    )
    sub.add_parser(
        "why",
        help="the row an id names (FV-D175, R-02-15, 02:A7, ...), or --page PATH",
        add_help=False,
    )
    sub.add_parser(
        "search",
        help="the best passages for WORDS, among the documents and the canon's rows",
        add_help=False,
    )
    sub.add_parser(
        "planes",
        help="the data-plane registry: list | show PLANE (no network)",
        description="Examples: ./dev planes list   ./dev planes show aieng-db",
        add_help=False,
    )
    sub.add_parser(
        "db",
        help="read-only database sessions: status | schema | query --plane P",
        description="Example: ./dev db status --plane lab-aieng-build04",
        add_help=False,
    )
    sub.add_parser(
        "sweep", help="the workaround sweep (A8) from BASE: hits fail; candidates need rulings",
        add_help=False,
    )  # fmt: skip
    sub.add_parser(
        "gate", help="the step gate (A10), its six lines; its real run is a step's gate issue",
        add_help=False,
    )  # fmt: skip
    sub.add_parser(
        "disposable", help="operate a dedicated stack and verify recovery", add_help=False
    )
    sub.add_parser(
        "sdk-fixture",
        help="seed the research catalog and run its local SDK fixtures",
        add_help=False,
    )
    for name, text in {**STACK_COMMANDS, **RUN_COMMANDS}.items():
        sub.add_parser(name, help=text, add_help=False)
    sub.add_parser(
        "cut",
        help="cut schema VERSION (mc-db-contract cut) | cut release RELEASE (a gate's line 5)",
        add_help=False,
    )
    sub.add_parser(
        "secrets",
        help="secrets list | push [NAME]... [--replace]: the store, filled from .env by"
        " deployments/local/secrets.toml",
        add_help=False,
    )
    argv = sys.argv[1:]
    if argv and argv[0] == "secrets":
        return run_in_environment([str(STACK.with_name("secrets_push.py")), *argv[1:]])
    if argv and argv[0] == "aieng":
        return run_in_environment([str(STACK.with_name("aieng_cloud.py")), *argv[1:]])
    if argv and argv[0] == "disposable":
        return run_in_environment([str(STACK.with_name("disposable_stack.py")), *argv[1:]])
    if argv and argv[0] == "sdk-fixture":
        return run_in_environment(["-m", "tests.acceptance.sdk_gateway_walk", *argv[1:]])
    # A literal --help can be a positional argument after "--".
    if len(argv) == 2 and argv[1] in {"-h", "--help"}:
        if argv[0] in STACK_COMMANDS:
            stack_parser().parse_args(argv)
        if argv[0] in RUN_COMMANDS:
            run_parser().parse_args(argv)
    if argv and argv[0] in STACK_COMMANDS:
        return run_in_environment([str(STACK), *argv])
    if argv and argv[0] in RUN_COMMANDS:
        return run_in_environment([str(RUNS), *argv])
    if argv and argv[0] == "cut":
        if len(argv) >= 3 and argv[1] == "release":
            return run_in_environment([str(CUT_RELEASE), *argv[2:]])
        if len(argv) < 3 or argv[1] != "schema":
            return fail(
                "usage: ./dev cut schema <version> | ./dev cut release <release>",
                "./dev cut schema 1.0.0, or ./dev cut release 0.1.0 at a gate",
            )
        return run_in_environment(["-m", "mission_control_db_contract.cli", "cut", *argv[2:]])
    if argv and argv[0] == "canon":
        return canon(argv[1:])
    if argv and argv[0] == "sweep":
        return sweep_main(argv[1:])
    if argv and argv[0] == "gate":
        return gate_main(argv[1:])
    if argv and argv[0] == "why":
        return why(argv[1:])
    if argv and argv[0] == "search":
        return run_in_environment([str(SEARCH), *argv[1:]])
    if argv and argv[0] in {"planes", "db"}:
        return planes(argv[0], argv[1:] or ["--help"])
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 2
    if args.command == "context":
        script = STACK.with_name("issue_context.py")
        return subprocess.run(
            [sys.executable, "-X", "utf8", str(script), args.issue], check=False
        ).returncode
    if args.command == "status":
        return status()
    if args.command == "doctor":
        return doctor()
    if args.command == "setup":
        return set_up()
    if args.command == "check":
        passed_on = [args.range] if args.range else []
        if args.message_file:
            passed_on += ["--message-file", args.message_file]
        return run_check(
            args.enforcer, args.root.resolve(), args.base, args.step, args.report, passed_on
        )
    if args.command == "review":
        return review(args.issue)
    if args.command == "docs":
        return docs(args.check, args.snapshot, args.root.resolve())
    return accept(args.key)


if __name__ == "__main__":
    sys.exit(main())
