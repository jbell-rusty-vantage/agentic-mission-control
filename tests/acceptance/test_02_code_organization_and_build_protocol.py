"""The acceptance walks of specification 02, code organization and the build protocol (its 18.3).

Run by `./dev accept 02-code-organization-and-build-protocol`. A walk that changes a file or makes a
commit does it in a scratch clone of the head, after `./dev setup`, and never in the working clone
(18.1); `DEV_LEDGER_DIR` and `DEV_SPECS_DIR` point at temporary folders, so that the hooks of the
scratch clone write nothing into the real ledger. Only the criteria `tests/acceptance/built.toml`
lists are walked; the others are `not_built` until the issue that closes them.
"""

from __future__ import annotations

import difflib
import json
import os
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import unquote, urlsplit

import psycopg
import pytest
from psycopg import sql

from mission_control_db_contract import ContractError, install
from mission_control_db_contract.check import RULES
from mission_control_db_contract.cut import SPINE
from mission_control_db_contract.disposable import (
    GENERATED,
    disposable_database,
    find_admin_url,
    find_superuser_url,
    replace_database,
)
from mission_control_db_contract.install import find_newest_version, install_from
from mission_control_db_contract.sources import LOGINS, OWNING_ROLES, read_source_version

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "dev"))
from dev_review import QUESTIONS  # noqa: E402 (tools/dev is not a package)
from toolchain import UV_MISSING, find_uv  # noqa: E402

# 02's acceptance criteria, in the order of its 18.3. A literal: `./dev accept` reads it unimported.
CRITERIA = (
    "AC-1", "AC-2", "AC-3", "AC-4", "AC-5", "AC-6", "AC-7",
    "AC-8", "AC-9", "AC-10", "AC-11", "AC-12", "AC-13",
)  # fmt: skip

LIST = "tools/quality/waiting.toml"
KEY = "02-code-organization-and-build-protocol"


def find_uv_or_fail() -> str:
    """`uv`, found as `./dev accept` finds it (`toolchain.find_uv`)."""
    uv = find_uv()
    assert uv is not None, UV_MISSING
    return uv


def run_dev(
    *args: str, env: dict[str, str] | None = None, cwd: Path = ROOT
) -> subprocess.CompletedProcess[str]:
    """`./dev`, through its shim, as a session runs it: `dev`, or `dev.ps1` with no `sh`."""
    command = ["sh", "./dev"] if shutil.which("sh") else ["pwsh", "-NoProfile", "-File", "dev.ps1"]
    return subprocess.run(
        [*command, *args], cwd=cwd, env=env,
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )  # fmt: skip


def run_tool(
    *args: str, env: dict[str, str] | None = None, cwd: Path = ROOT
) -> subprocess.CompletedProcess[str]:
    """`mc-db-contract`, in the repository's environment."""
    return subprocess.run(
        [find_uv_or_fail(), "run", "--no-sync", "mc-db-contract", *args], cwd=cwd, env=env,
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )  # fmt: skip


class Clone:
    """A scratch clone of the head, with its own environment."""

    def __init__(self, path: Path, env: dict[str, str]) -> None:
        self.path = path
        self.env = env
        self.first_env = dict(env)  # what each walk starts from (`fresh_clone`)

    def run(self, *command: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            list(command),
            cwd=self.path,
            env=self.env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )

    def dev(self, *args: str) -> subprocess.CompletedProcess[str]:
        return run_dev(*args, env=self.env, cwd=self.path)

    def run_git(self, *args: str) -> str:
        done = self.run("git", *args)
        assert done.returncode == 0, f"git {' '.join(args)}: {done.stderr}"
        return done.stdout.strip()


def _remove(path: Path) -> None:
    def retry_writable(function, target, _info):  # type: ignore[no-untyped-def]
        Path(target).chmod(stat.S_IWRITE)
        function(target)

    shutil.rmtree(path, onexc=retry_writable)


@pytest.fixture(scope="module")
def clone() -> Iterator[Clone]:
    """`git clone` of the head under `.scratch/`, on the drive of the package caches, then setup."""
    scratch_root = ROOT / ".scratch"
    scratch_root.mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="accept-02-", dir=scratch_root))
    side = Path(tempfile.mkdtemp(prefix="accept-02-side-"))
    (side / "ledger").mkdir()
    (side / "specs").mkdir()
    env = {k: v for k, v in os.environ.items() if k not in {"VIRTUAL_ENV", "CI"}}
    env |= {
        "DEV_LEDGER_DIR": str(side / "ledger"),
        "DEV_SPECS_DIR": str(side / "specs"),
        "DEV_AGENT": "claude",
        "DEV_SECOND_PASS": "off",
        "GIT_AUTHOR_NAME": "acceptance walk",
        "GIT_AUTHOR_EMAIL": "walk@example.invalid",
        "GIT_COMMITTER_NAME": "acceptance walk",
        "GIT_COMMITTER_EMAIL": "walk@example.invalid",
    }
    try:
        subprocess.run(["git", "clone", "--quiet", str(ROOT), str(folder / "clone")], check=True)
        walk = Clone(folder / "clone", env)
        done = walk.dev("setup")
        assert done.returncode == 0, f"./dev setup exited {done.returncode}\n{done.stderr}"
        yield walk
    finally:
        _remove(folder)
        _remove(side)


@pytest.fixture(autouse=True)
def fresh_clone(request: pytest.FixtureRequest) -> None:
    """Each walk that takes the shared scratch clone starts from the head it was cloned at, with
    nothing a walk before it committed or left untracked (round 2's testing finding 5)."""
    if "clone" in request.fixturenames:
        walk = request.getfixturevalue("clone")
        reset_clone(walk, ".")
        walk.env.clear()
        walk.env.update(walk.first_env)  # no walk's PATH or settings reach the next (round 3)


def read_entries(clone: Clone) -> list[dict[str, object]]:
    return tomllib.loads((clone.path / LIST).read_text(encoding="utf-8")).get("waiting", [])


def is_covered(entries: list[dict[str, object]], path: str) -> bool:
    return any(path == e["path"] or path.startswith(f"{e['path']}/") for e in entries)


def test_ac_8_an_entry_added_is_refused_and_one_removed_passes(clone: Clone) -> None:
    """AC-8. An entry is added to the waiting list; another is removed. Proves R-02-12, R-02-63."""
    put_blr_on_path(clone)  # its step 2 commits through the hooks
    # Give the scratch clone an existing entry to retire even after the real list is exhausted.
    removed = "docs/DEVELOPMENT.md"
    clone.run_git("restore", "--source=step-0", "--staged", "--worktree", "--", removed)
    waiting = clone.path / LIST
    original = waiting.read_bytes()
    with waiting.open("a", encoding="utf-8", newline="\n") as file:
        file.write(f'\n[[waiting]]\npath = "{removed}"\nstep = 2\nowner = "none"\n')
    clone.run_git("add", LIST)
    clone.run_git("commit", "--quiet", "--no-verify", "-m", "walk: seed the removable entry")
    entries = read_entries(clone)
    at_step_zero = clone.run_git("ls-tree", "-r", "--name-only", "step-0").splitlines()
    added = next(
        p for p in at_step_zero if (clone.path / p).is_file() and not is_covered(entries, p)
    )

    # Step 1: add an entry, commit with --no-verify, check against the commit before it.
    with (clone.path / LIST).open("a", encoding="utf-8", newline="\n") as file:
        file.write(f'\n[[waiting]]\npath = "{added}"\nstep = 2\nowner = "none"\n')
    clone.run_git("commit", "--quiet", "--no-verify", "--all", "--message", "walk: add an entry")
    grown = clone.dev("check", "waiting", "--base", "HEAD~1")
    assert grown.returncode == 1, grown.stdout + grown.stderr
    # 18.3: "prints the `waiting.grown` line naming the entry": one line, that rule, that path.
    lines = grown.stdout.splitlines()
    assert len(lines) == 1, grown.stdout
    assert lines[0].startswith(f"waiting.grown: {added}: "), grown.stdout

    # Step 2: undo it; remove an entry and delete its path; commit through the hooks; check.
    clone.run_git("reset", "--quiet", "--hard", "HEAD~1")
    waiting.write_bytes(original)
    clone.run_git("rm", "--quiet", removed)
    clone.run_git("add", LIST)
    message = "walk: remove an entry and its path\n\nRefs: MCB-6\n"  # the commit-msg hook reads it
    committed = clone.run("git", "commit", "--message", message)
    assert committed.returncode == 0, committed.stdout + committed.stderr
    shrunk = clone.dev("check", "waiting", "--base", "HEAD~1")
    assert shrunk.returncode == 0, shrunk.stdout + shrunk.stderr
    assert shrunk.stdout == ""


# ------------------------------------------------------------- AC-5 and AC-6: the contract package

PACKAGE = "packages/mission-control-db-contract"
PLANTED = ROOT / "tests" / "enforcers" / "contract"
DATA = ROOT / "tests" / "acceptance" / "data" / "02"
# One planted case for each branch of a rule that the eight planted packages do not reach.
BRANCHES = DATA / "contract-branches"
CUT_PAIR = DATA / "cut-removes-a-function"
LOGIN_PASSWORD = "SELECT rolname, rolpassword FROM pg_authid WHERE rolname = ANY(%s) ORDER BY 1"
ADMIN_GRANTS = """
SELECT r.rolname, a.inherit_option, a.set_option
  FROM pg_auth_members a JOIN pg_roles r ON r.oid = a.roleid
 WHERE a.member = to_regrole(current_user) AND a.grantor = to_regrole(current_user)
   AND r.rolname = ANY(%s)
 ORDER BY 1
"""
# A planted case is the base plus one hand change, one hunk of the diff from a fresh generate;
# these two need two: a function's owner is the header of its CREATE and of its REVOKE, and a
# schema owned by another role needs, in roles.sql, the membership its ALTER SCHEMA runs under.
TWO_HUNKS = frozenset({"function_owner", "schema_owner-another-owner"})
# What an install could change, read from the catalogs by the walk itself, not by the tool's
# fingerprint: the schema; its relations, columns, constraints, functions and policies; and the
# nine roles' attributes and memberships. Passwords are left out: steps 2 and 3 set them.
WALK_CATALOG = """
SELECT 'schema', nspname, pg_get_userbyid(nspowner), coalesce(nspacl::text, ''), '', ''
  FROM pg_namespace WHERE nspname = 'mission_control'
UNION ALL
SELECT 'relation', c.relname, c.relkind::text, pg_get_userbyid(c.relowner),
       coalesce(c.relacl::text, ''), c.relrowsecurity::text || ' ' || c.relforcerowsecurity::text
  FROM pg_class c WHERE c.relnamespace = 'mission_control'::regnamespace
UNION ALL
SELECT 'column', c.relname || '.' || a.attname, format_type(a.atttypid, a.atttypmod),
       a.attnotnull::text, coalesce(pg_get_expr(d.adbin, d.adrelid), ''), ''
  FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
  LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
 WHERE c.relnamespace = 'mission_control'::regnamespace AND a.attnum > 0 AND NOT a.attisdropped
UNION ALL
SELECT 'constraint', conrelid::regclass::text || '.' || conname, contype::text,
       pg_get_constraintdef(oid), '', ''
  FROM pg_constraint WHERE connamespace = 'mission_control'::regnamespace
UNION ALL
SELECT 'function', p.oid::regprocedure::text, md5(pg_get_functiondef(p.oid)),
       pg_get_userbyid(p.proowner), coalesce(p.proacl::text, ''), coalesce(p.proconfig::text, '')
  FROM pg_proc p WHERE p.pronamespace = 'mission_control'::regnamespace
UNION ALL
SELECT 'policy', tablename || '.' || policyname, cmd, permissive, roles::text,
       coalesce(qual, '') || ' | ' || coalesce(with_check, '')
  FROM pg_policies WHERE schemaname = 'mission_control'
UNION ALL
SELECT 'role', rolname,
       concat_ws(' ', rolsuper, rolinherit, rolcreaterole, rolcreatedb, rolcanlogin,
                 rolreplication, rolbypassrls, rolconnlimit), '', '', ''
  FROM pg_roles WHERE rolname = ANY(%(roles)s)
UNION ALL
SELECT 'membership', r.rolname || ' to ' || m.rolname, a.inherit_option::text,
       a.set_option::text, a.admin_option::text, ''
  FROM pg_auth_members a JOIN pg_roles r ON r.oid = a.roleid JOIN pg_roles m ON m.oid = a.member
 WHERE r.rolname = ANY(%(roles)s) OR m.rolname = ANY(%(roles)s)
ORDER BY 1, 2, 3, 4, 5, 6
"""


def write_cut_specifications(folder: Path, package: Path) -> None:
    """Stand in for the specifications named by the newest cut in the scratch clone."""
    version = find_newest_version(package / "versions")
    assert version is not None
    manifest = json.loads((package / "versions" / version / "manifest.json").read_text("utf-8"))
    (folder / "mc").mkdir(parents=True, exist_ok=True)
    for entry in manifest["specifications"]:
        key = entry["key"]
        (folder / "mc" / f"{key}.md").write_text(
            f"# {key}: a fixture of the walk\n", encoding="utf-8"
        )


def read_tree(folder: Path) -> dict[str, bytes]:
    return {
        p.relative_to(folder).as_posix(): p.read_bytes()
        for p in sorted(folder.rglob("*"))
        if p.is_file()
    }


def copy_sources(package: Path, target: Path) -> Path:
    """A planted package's sources, without its generated/ and its expected line."""
    shutil.copytree(package, target, ignore=shutil.ignore_patterns("generated", "expected.txt"))
    return target


def replace_once(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"{path.name}: {old!r}"
    path.write_text(text.replace(old, new), encoding="utf-8", newline="\n")


def count_hunks(fresh: Path, hand: Path) -> int:
    """The hunks of the diff, with no lines of context, from a fresh `generated/` to a planted one,
    over the two files a hand change touches: `roles.sql` and `schema.sql`."""
    hunks = 0
    for name in ("roles.sql", "schema.sql"):
        diff = difflib.unified_diff(
            (fresh / name).read_text(encoding="utf-8").splitlines(),
            (hand / name).read_text(encoding="utf-8").splitlines(),
            n=0,
            lineterm="",
        )
        hunks += sum(line.startswith("@@") for line in diff)
    return hunks


def list_version_folders(folder: Path) -> list[str]:
    """The versions of a `versions/` folder that hold a `schema.sql`, by their numbers: the walk's
    own listing, not the tool's."""
    found = [p.name for p in folder.iterdir() if (p / "schema.sql").is_file()]
    return sorted(found, key=lambda v: tuple(int(n) for n in v.split(".")))


def read_login_passwords(connection: psycopg.Connection) -> dict[str, str | None]:
    return dict(connection.execute(LOGIN_PASSWORD, (list(LOGINS),)).fetchall())


def read_admin_grants(connection: psycopg.Connection) -> list[tuple[str, bool, bool]]:
    """The owning roles the current user granted itself, with their INHERIT and SET options."""
    return connection.execute(ADMIN_GRANTS, (list(OWNING_ROLES),)).fetchall()


def read_walk_catalog(connection: psycopg.Connection) -> list[tuple[str, ...]]:
    roles = [*OWNING_ROLES, *LOGINS]
    return connection.execute(WALK_CATALOG, {"roles": roles}).fetchall()


# The settings of 01 that `./dev up` writes for build step 1 (01, 5.9 and 7.8); MC_SEED_DIR and
# MC_PROVIDER_TABLE_DIR are read from build step 2, and MC_HOLD_DIR is never written by `./dev up`.
SETTINGS_OF_01 = (
    "MC_INSTALLATION", "MC_DATABASE_URL_ADMIN", "MC_TEMPORAL_ADDRESS", "MC_TEMPORAL_NAMESPACE",
    "MC_API_BIND", "MC_INGRESS_BIND", "MC_SCHEDULER_HEALTH_BIND", "MC_WORK_HEALTH_BIND",
    "MC_API_URL", "MC_AGENT_SLOTS", "MC_ISSUER", "MC_ISSUER_JWKS", "MC_ISSUER_KEY_FILE",
    "MC_INSTALLATION_FILE", "MC_PRODUCTION",
)  # fmt: skip
HEALTH_SETTINGS = (
    "MC_API_BIND",
    "MC_INGRESS_BIND",
    "MC_SCHEDULER_HEALTH_BIND",
    "MC_WORK_HEALTH_BIND",
)
SERVICES = ("object-storage", "postgres", "temporal", "temporal-store")


def test_ac_4_the_stack_starts_on_a_machine_with_no_database() -> None:
    import urllib.request

    from mission_control.release import CONTRACT_BELOW, CONTRACT_MIN
    from mission_control_db_contract.disposable import (
        find_generated_folder,
        find_stack_tree,
        read_env_file,
    )

    # Step 1: `./dev up --fresh`.
    done = run_dev("up", "--fresh")
    assert done.returncode == 0, done.stderr
    tree = find_stack_tree(ROOT)  # the stack is the main tree's, as `./dev up` finds it
    local_env = find_generated_folder(ROOT) / "local.env"
    env = read_env_file(local_env)
    # The compose file's four services run.
    compose = [
        "docker", "compose",
        "-f", str(tree / "deployments" / "local" / "compose.yaml"), "--env-file", str(local_env),
        "ps", "--services", "--status", "running",
    ]  # fmt: skip
    running = subprocess.run(compose, capture_output=True, text=True, check=False)
    assert running.returncode == 0, running.stderr
    assert sorted(running.stdout.split()) == list(SERVICES)
    # The installer ran: contract_version() is a version the release serves.
    with psycopg.connect(env["MC_DATABASE_URL_ADMIN"], autocommit=True) as connection:
        connection.execute("SET ROLE mc_installation")
        row = connection.execute("SELECT mission_control.contract_version()").fetchone()
    assert row is not None
    version = tuple(int(part) for part in str(row[0]).split("."))
    assert CONTRACT_MIN <= version < CONTRACT_BELOW
    # Step 2: each health check answers 200.
    for setting in HEALTH_SETTINGS:
        with urllib.request.urlopen(f"http://{env[setting]}/healthz", timeout=5) as reply:
            assert reply.status == 200, setting
    # local.env holds a password for each of the seven logins and every setting of 01.
    for login in LOGINS:
        url = env[f"MC_DATABASE_URL_{login.removeprefix('mc_').upper()}"]
        assert unquote(urlsplit(url).password or ""), login
    assert all(env.get(name) for name in SETTINGS_OF_01), [
        name for name in SETTINGS_OF_01 if not env.get(name)
    ]
    # Step 3: the file is ignored, and `git status` does not list it.
    relative = local_env.relative_to(tree).as_posix()
    ignored = subprocess.run(
        ["git", "check-ignore", relative], cwd=tree, capture_output=True, text=True, check=False
    )
    assert ignored.returncode == 0 and ignored.stdout.strip() == relative, ignored
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=tree, capture_output=True, text=True, check=False
    )
    assert "local.env" not in status.stdout


def test_ac_5_the_contract_check_on_the_stack_and_on_each_planted_package() -> None:
    """AC-5. Proves R-02-14, R-02-30; SD-26."""
    # Step 1: the contract enforcer, as a session runs it, on the database ./dev up built.
    done = run_dev("check", "contract", "--root", str(ROOT))
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout == ""

    # The enforcer's rules are the contract check's, and each has its planted package.
    listed = subprocess.run(
        [find_uv_or_fail(), "run", "--no-sync", "python", "-X", "utf8", "-P",
         "tools/quality/_launch.py", "contract", "--rules"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=False,
    )  # fmt: skip
    assert tuple(listed.stdout.split()) == RULES, listed.stdout + listed.stderr
    assert sorted(p.name for p in PLANTED.iterdir() if p.is_dir()) == sorted(RULES)

    # Step 2: each planted package, installed into a disposable database of its own; then each
    # planted branch case the same way. Each prints its one line, of its rule.
    branches = sorted(p for p in BRANCHES.iterdir() if p.is_dir())
    planted = [*(PLANTED / rule for rule in RULES), *branches]
    for folder in planted:
        proven = run_tool("prove", "--generated", str(folder / "generated"))
        expected = (folder / "expected.txt").read_text(encoding="utf-8")
        assert proven.returncode == 1, f"{folder.name}: exit {proven.returncode}\n{proven.stderr}"
        assert proven.stdout == expected, f"{folder.name}: printed\n{proven.stdout}"
        rule = expected.removeprefix("contract.").split(":", 1)[0]
        assert folder.name == rule or folder.name.startswith(f"{rule}-"), folder.name
    assert {b.name.split("-", 1)[0] for b in branches} <= set(RULES)

    superuser = {**os.environ, "DEV_POSTGRES_URL": find_superuser_url(ROOT)}
    with tempfile.TemporaryDirectory(prefix="ac-5-") as scratch:
        # Each planted generated/, of a package and of a branch case, is a hand change: a fresh
        # generate of its sources passes the check, and differs from it by one hunk.
        for folder in planted:
            fresh = copy_sources(folder, Path(scratch) / folder.name)
            generated = run_tool("generate", "--root", str(fresh), env=superuser)
            assert generated.returncode == 0, f"{folder.name}: {generated.stderr}"
            proven = run_tool("prove", "--generated", str(fresh / "generated"), env=superuser)
            assert (proven.returncode, proven.stdout) == (0, ""), f"{folder.name}: {proven.stdout}"
            hunks = count_hunks(fresh / "generated", folder / "generated")
            wanted = 2 if folder.name in TWO_HUNKS else 1
            assert hunks == wanted, f"{folder.name}: {hunks} hunks from what generate writes"

        # Step 1 again, on a root whose stack holds a planted violation: a Git tree of its own,
        # whose local.env names a disposable database where tenant_key's package is installed.
        planted_root = Path(scratch) / "planted-root"
        package = planted_root / PACKAGE
        shutil.copytree(PLANTED / "tenant_key", package)
        subprocess.run(["git", "init", "--quiet", "-b", "main", str(planted_root)], check=True)
        with disposable_database(ROOT) as connection:
            install_from(connection, {}, package / "generated", read_source_version(package))
            url = replace_database(find_superuser_url(ROOT), str(connection.info.dbname))
            generated_folder = planted_root / GENERATED
            generated_folder.mkdir(parents=True)
            (generated_folder / "local.env").write_text(
                f"MC_DATABASE_URL_ADMIN={url}\n", encoding="utf-8"
            )
            broken = run_dev("check", "contract", "--root", str(planted_root))
        assert broken.returncode == 1, broken.stdout + broken.stderr
        assert broken.stdout == (package / "expected.txt").read_text(encoding="utf-8")


def test_ac_6_generate_gives_the_same_bytes_twice_and_prove_passes(clone: Clone) -> None:
    """AC-6. Proves R-02-14, R-02-28; the order of schema.sql, steps 3 and 4 of the install, and
    rule 5 of the cut (SD-111)."""
    env = clone.env | {"DEV_POSTGRES_URL": find_superuser_url(ROOT)}
    package = clone.path / PACKAGE
    write_cut_specifications(Path(env["DEV_SPECS_DIR"]), package)

    # Steps 1 and 2: generate twice on unchanged sources; the same bytes, and the committed ones.
    first = run_tool("generate", env=env, cwd=clone.path)
    assert first.returncode == 0, first.stderr
    once = read_tree(package / "generated")
    second = run_tool("generate", env=env, cwd=clone.path)
    assert second.returncode == 0, second.stderr
    assert read_tree(package / "generated") == once
    assert once == read_tree(ROOT / PACKAGE / "generated")

    # Step 3: the next minor version after the head's newest, proven on a disposable database:
    # installed, installed again with nothing changed, and the version before it, which the walk
    # lists itself, refused naming both.
    held = list_version_folders(package / "versions")
    assert held, "the head holds no schema version"
    major, minor, _ = (int(n) for n in held[-1].split("."))
    following = f"{major}.{minor + 1}.0"
    before = held[-1]
    cut = run_dev("cut", "schema", following, env=env, cwd=clone.path)
    assert cut.returncode == 0, cut.stdout + cut.stderr
    assert (package / "versions" / following / "schema.sql").is_file()
    assert f"RETURN '{following}';" in (package / "functions" / "contract_version.sql").read_text(
        "utf-8"
    )
    assert f"prove: a second install of {following} changed nothing" in cut.stderr, cut.stderr
    refusal = f"the database holds schema version {following}; {before} was asked for"
    assert f"prove: {before} was refused: {refusal}" in cut.stderr, cut.stderr

    # The install's steps 2 and 3 with passwords asked for one login, inside a transaction rolled
    # back at the end (roles are the cluster's): only that login's password is set, and the same
    # version again sets it and changes nothing else, by the walk's own reading of the catalogs.
    version = find_newest_version()
    assert version is not None
    with disposable_database(ROOT) as connection, connection.transaction(force_rollback=True):
        passwords = read_login_passwords(connection)
        assert install(connection, {"mc_api": "walk-password-one"}, version) == "installed"
        first_set = read_login_passwords(connection)
        assert first_set["mc_api"] != passwords["mc_api"]
        assert {k: v for k, v in first_set.items() if k != "mc_api"} == {
            k: v for k, v in passwords.items() if k != "mc_api"
        }
        catalog = read_walk_catalog(connection)
        assert install(connection, {"mc_api": "walk-password-two"}, version) == "unchanged"
        second_set = read_login_passwords(connection)
        assert second_set["mc_api"] != first_set["mc_api"]
        assert {k: v for k, v in second_set.items() if k != "mc_api"} == {
            k: v for k, v in passwords.items() if k != "mc_api"
        }
        assert read_walk_catalog(connection) == catalog

    # 02's BUILD-QUESTIONS.md, entry 17: on a cluster whose owning roles another role made, an
    # admin role without the ADMIN option on them is refused. Inside a transaction rolled back at
    # the end, a throwaway CREATEROLE role, not a superuser, installs.
    with disposable_database(ROOT) as connection, connection.transaction(force_rollback=True):
        admin = f"walk_admin_{secrets.token_hex(4)}"
        connection.execute(sql.SQL("CREATE ROLE {} CREATEROLE").format(sql.Identifier(admin)))
        connection.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(admin)))
        with pytest.raises(ContractError) as refused:
            install(connection, {}, version)
        assert str(refused.value) == (
            f"the role mc_owner exists and {admin} holds no ADMIN option on it: another role made"
            " it on this cluster before this install (locally: ./dev up --fresh, which installs"
            " before any disposable database is made)"
        )

    # 19.3: the install's step 2 as the stack's admin role, `mc_admin`, no superuser, which holds
    # the ADMIN option on the owning roles. On a disposable database it may create a schema in,
    # inside a transaction rolled back at the end (memberships are the cluster's), the grants
    # `mc_admin` made itself are revoked, then the install grants the two owning roles to it again
    # with SET and without INHERIT, read from pg_auth_members, and it may SET ROLE to each.
    admin_url = find_admin_url(ROOT)
    admin_role = unquote(urlsplit(admin_url).username or "")
    with disposable_database(ROOT) as superuser:
        database = str(superuser.info.dbname)
        superuser.execute(
            sql.SQL("GRANT CREATE ON DATABASE {} TO {}").format(
                sql.Identifier(database), sql.Identifier(admin_role)
            )
        )
        with (
            psycopg.connect(replace_database(admin_url, database), autocommit=True) as connection,
            connection.transaction(force_rollback=True),
        ):
            assert connection.execute(
                "SELECT rolsuper FROM pg_roles WHERE rolname = current_user"
            ).fetchone() == (False,)
            for role in OWNING_ROLES:
                connection.execute(
                    sql.SQL("REVOKE {} FROM {} GRANTED BY {}").format(
                        sql.Identifier(role), sql.Identifier(admin_role), sql.Identifier(admin_role)
                    )
                )
            assert read_admin_grants(connection) == []
            assert install(connection, {}, version) == "installed"
            assert read_admin_grants(connection) == [
                (role, False, True) for role in sorted(OWNING_ROLES)
            ]
            for role in OWNING_ROLES:
                connection.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))
                assert connection.execute("SELECT current_user").fetchone() == (role,)
                connection.execute("RESET ROLE")

    with tempfile.TemporaryDirectory(prefix="ac-6-") as folder:
        # 5.13's refusals of generate, word for word: its two invalid examples, then the key
        # table's `installation` on a table with tenant_id and an empty reason on a function.
        tenant_key = PLANTED / "tenant_key"
        lock_entry = '[table.lock]\nscope = "tenant"\nreason = ""\n'
        tenant_function = (
            '[function.create_tenant]\nscope = "installation"\n'
            'reason = "It creates the tenant a transaction would be bound to"\n'
        )
        generate_refusals = (
            ("no-tenant-column", "tables/lock.sql", "  tenant_id uuid NOT NULL,\n", "",
             '[table.lock]: scope "tenant" and tables/lock.sql has no tenant_id column'),
            ("no-reason", "declarations.toml", '[table.tenant]\nscope = "tenant"\n',
             '[table.tenant]\nscope = "installation"\n',
             '[table.tenant]: scope "installation" with no reason'),
            ("installation-with-tenant-id", "declarations.toml", lock_entry,
             '[table.lock]\nscope = "installation"\nreason = "a walk"\n',
             '[table.lock]: scope "installation" and tables/lock.sql has a tenant_id column'),
            ("function-no-reason", "declarations.toml", tenant_function,
             '[function.create_tenant]\nscope = "installation"\nreason = ""\n',
             '[function.create_tenant]: scope "installation" with no reason'),
        )  # fmt: skip
        for name, file, old, new, line in generate_refusals:
            sources = copy_sources(tenant_key, Path(folder) / name)
            replace_once(sources / file, old, new)
            refused_generate = run_tool("generate", "--root", str(sources), env=env)
            assert refused_generate.returncode == 1, (
                f"{name}: {refused_generate.stdout}{refused_generate.stderr}"
            )
            assert refused_generate.stderr == (
                f"mc-db-contract generate: declarations.toml: {line}\n"
            ), name

        # 5.13's third invalid example, from the declaration: generate passes, the check refuses.
        tenant_scoped = copy_sources(tenant_key, Path(folder) / "create-tenant-tenant-scoped")
        replace_once(
            tenant_scoped / "declarations.toml",
            tenant_function,
            '[function.create_tenant]\nscope = "tenant"\nreason = ""\n',
        )
        generated = run_tool("generate", "--root", str(tenant_scoped), env=env)
        assert generated.returncode == 0, generated.stdout + generated.stderr
        checked = run_tool("prove", "--generated", str(tenant_scoped / "generated"), env=env)
        assert (checked.returncode, checked.stdout) == (
            1,
            "contract.function_owner: create_tenant: owned by mc_owner and in the closed list of"
            " installation-scoped functions\n",
        ), checked.stdout + checked.stderr

        # Step 4: the planted pair, whose later version removes a function of the earlier; then
        # cut's other refusals on it. Each leaves the tree as it was.
        pair = Path(folder) / "package"
        shutil.copytree(CUT_PAIR, pair)
        pristine = read_tree(pair)
        no_specs = {k: v for k, v in env.items() if k != "DEV_SPECS_DIR"}
        empty_specs = Path(folder) / "no-specifications"
        empty_specs.mkdir()
        missing = empty_specs / "mc" / f"{SPINE[0]}.md"
        refusals = (
            (("cut", "1.1.0"), env, "cut: 1.1.0 lacks the function create_tenant of 1.0.0\n", ""),
            (("cut", "1.0.0"), env, "cut: versions/1.0.0 exists already; a version is cut once\n",
             ""),
            (("cut", "1.1"), env, "",
             "mc-db-contract cut: 1.1 is not a version <major>.<minor>.<patch>\n"),
            (("cut", "1.1.0"), no_specs, "",
             "mc-db-contract cut: DEV_SPECS_DIR is not set: a cut names the specifications it"
             " was cut from\n"),
            (("cut", "1.1.0"), env | {"DEV_SPECS_DIR": str(empty_specs)}, "",
             f"mc-db-contract cut: {missing} is missing: a cut hashes each specification it is"
             " cut from\n"),
        )  # fmt: skip
        for args, run_env, stdout, stderr in refusals:
            done = run_tool(*args, "--root", str(pair), env=run_env)
            assert done.returncode == 1, done.stdout + done.stderr
            assert (done.stdout, done.stderr) == (stdout, stderr)
            assert read_tree(pair) == pristine  # a refused cut leaves the tree as it was

        # Rule 5's table and column branches: the pair with create_tenant back, and the later
        # version lacking the table lock, then lacking one column of it. Then a cut whose proof
        # fails: the later version with a column application, which tenant_key refuses; the cut
        # writes no versions/ and restores the version line.
        for branch, expected in (
            ("table", "cut: 1.1.0 lacks the table lock of 1.0.0\n"),
            ("column", "cut: 1.1.0 lacks the column lock.subject_id of 1.0.0\n"),
            ("proof", "contract.tenant_key: lock: a column application on a table but tenant\n"),
        ):
            later = Path(folder) / f"pair-{branch}"
            shutil.copytree(CUT_PAIR, later)
            shutil.copyfile(
                tenant_key / "functions" / "create_tenant.sql",
                later / "functions" / "create_tenant.sql",
            )
            entry = tenant_key.joinpath("declarations.toml").read_text(encoding="utf-8")
            block = entry[entry.index("[function.create_tenant]") : entry.index("[read.")]
            declarations = later / "declarations.toml"
            replace_once(declarations, "[read.lock_by_hash]", f"{block}[read.lock_by_hash]")
            if branch == "table":
                (later / "tables" / "lock.sql").unlink()
                (later / "reads" / "lock_by_hash.sql").unlink()
                replace_once(declarations, lock_entry, "")
                replace_once(
                    declarations,
                    '[read.lock_by_hash]\nlogins = ["mc_api"]\ntables = ["lock"]\n',
                    "",
                )
            elif branch == "column":
                replace_once(later / "tables" / "lock.sql", "  subject_id uuid NOT NULL,\n", "")
            else:
                replace_once(
                    later / "tables" / "lock.sql",
                    "  subject_id uuid NOT NULL,\n",
                    "  subject_id uuid NOT NULL,\n  application text,\n",
                )
            unchanged = read_tree(later)
            done = run_tool("cut", "1.1.0", "--root", str(later), env=env)
            assert (done.returncode, done.stdout) == (1, expected), done.stdout + done.stderr
            assert read_tree(later) == unchanged  # no versions/1.1.0; the version line restored
            assert not (later / "versions" / "1.1.0").exists()


def test_ac_6_accept_walks_nothing_on_a_stack_that_is_not_this_sessions(clone: Clone) -> None:
    """`./dev accept` in the scratch clone, a stack tree of its own whose stack is down (it has no
    `deployments/local/.generated/`) and whose ledger is its own `DEV_LEDGER_DIR`: exit 2, and
    `evidence/acceptance/` gains nothing. With the claim free, the walk takes it and gives it back,
    and says both on stderr; a claim this session held already stays; with the claim another
    session holds, it waits (2 seconds here, by `DEV_CLAIM_WAIT_SECONDS`), then names the holder
    and leaves its claim. 18.3 asks no walk of these."""
    evidence = clone.path / "evidence" / "acceptance"
    claim = Path(clone.env["DEV_LEDGER_DIR"]) / "stack-claim.md"
    assert not (clone.path / GENERATED).exists()
    written = read_tree(evidence)
    taken = "dev: took the local stack's claim for this walk"
    given_back = "dev: gave back the local stack's claim"

    down = clone.dev("accept", KEY)
    assert down.returncode == 2, down.stdout + down.stderr
    assert "the local stack is not up: ./dev up" in down.stderr, down.stderr
    lines = down.stderr.splitlines()
    assert taken in lines and given_back in lines, down.stderr
    assert lines.index(taken) < lines.index(given_back), down.stderr
    assert read_tree(evidence) == written
    assert not claim.exists()  # taken for the walk, and given back

    own = f"# The local stack is taken\n\nWorking tree: {clone.path.resolve()}\nAgent: claude\n"
    claim.write_text(own, encoding="utf-8", newline="\n")
    try:
        held_here = clone.dev("accept", KEY)
        assert held_here.returncode == 2, held_here.stdout + held_here.stderr
        assert "the local stack is not up: ./dev up" in held_here.stderr, held_here.stderr
        lines = held_here.stderr.splitlines()
        assert taken not in lines and given_back not in lines, held_here.stderr
        assert read_tree(evidence) == written
        assert claim.read_text(encoding="utf-8") == own  # this session's claim stays
    finally:
        claim.unlink(missing_ok=True)

    another = Path(tempfile.gettempdir()).resolve() / "another-session"
    text = f"# The local stack is taken\n\nWorking tree: {another}\nAgent: codex\n"
    claim.write_text(text, encoding="utf-8")
    try:
        held = run_dev(
            "accept", KEY, env=clone.env | {"DEV_CLAIM_WAIT_SECONDS": "2"}, cwd=clone.path
        )
        assert held.returncode == 2, held.stdout + held.stderr
        assert (
            f"the local stack is still claimed by the session of {another} (codex), in {claim}"
            " after 2 seconds"
        ) in held.stderr, held.stderr
        assert read_tree(evidence) == written
        assert claim.read_text(encoding="utf-8") == text  # the other session's claim stays
    finally:
        claim.unlink(missing_ok=True)


# ---------------------------------------------------------------------- AC-13: a release cut

SHOW_STATUS = "src/mission_control/application/edge/show_status.py"
LOST = "    production: bool  # `MC_PRODUCTION` (SD-164)\n"


def test_ac_13_a_release_cut_after_a_read_loses_a_field(clone: Clone) -> None:
    """AC-13. `./dev cut release 0.1.0` writes the release; after `show_status`'s reply loses a
    field, `./dev cut release 0.1.1` fails with one `surfaces.reads` line for each release before it
    in `releases/` (0.1.0, and 0.2.0 since the gate of step 2). Proves R-02-24."""
    try:
        first = clone.dev("cut", "release", "0.1.0")
        assert first.returncode == 0, first.stdout + first.stderr
        release = clone.path / "releases" / "0.1.0"
        assert (release / "registry.json").is_file() and (release / "release.toml").is_file()
        written = tomllib.loads((release / "release.toml").read_text(encoding="utf-8"))
        assert written["release"] == "0.1.0"
        assert written["commit"] == clone.run_git("rev-parse", "HEAD")
        assert {"cut_at", "contract_min", "contract_below"} <= set(written)
        shipped = clone.path / "src" / "mission_control" / "shipped" / "registry.json"
        assert shipped.read_bytes() == (release / "registry.json").read_bytes()
        release_py = (clone.path / "src" / "mission_control" / "release.py").read_text("utf-8")
        assert 'RELEASE = "0.1.0"' in release_py  # 7.4: the cut writes the release first

        source = clone.path / SHOW_STATUS
        text = source.read_text(encoding="utf-8")
        assert text.count(LOST) == 1
        source.write_text(text.replace(LOST, ""), encoding="utf-8", newline="\n")
        second = clone.dev("cut", "release", "0.1.1")
        assert second.returncode == 1, second.stdout + second.stderr
        released = sorted(
            folder.name
            for folder in (clone.path / "releases").iterdir()
            if folder.is_dir() and folder.name != "0.1.1"
        )
        assert "0.1.0" in released
        lines = [
            "surfaces.reads: releases/0.1.1/registry.json: show_status: the reply lost the field "
            f"production since {name}"
            for name in released
        ]
        assert sorted(second.stdout.splitlines()) == lines, second.stdout
    finally:
        clone.run_git("reset", "--quiet", "--hard", "origin/HEAD")
        shipped_folder = "src/mission_control/shipped"
        clone.run_git("clean", "--quiet", "-d", "--force", "releases", shipped_folder)


# --------------------------------------------------------------------- AC-12: the workaround sweep

RULINGS = "tools/quality/sweep-rulings.toml"
STEP_ZERO = "step-0"
SWEPT = "src/mission_control/domain/surface/edge_types.py"  # off the waiting list since MCB-3


def write_ruling(clone: Clone, baseline: str, text: str, ruling: str) -> None:
    rows = (
        f'[[ruling]]\nsearch = 5\npath = "{SWEPT}"\ntext = "{text}"\nruling = "{ruling}"\n'
        'reason = "the walk of AC-12 (02, 18.3)"\nstep = 1\n'
    )
    (clone.path / RULINGS).write_text(baseline + "\n" + rows, encoding="utf-8", newline="\n")


def test_ac_12_the_sweep_fails_twice_then_passes(clone: Clone) -> None:
    """AC-12. `./dev sweep step-0` fails on a `TODO`, then on a candidate ruled a defect, and passes
    once that ruling is `allowed`. Proves R-02-38, R-02-45.

    From `step-0`, as 18.3 writes it. A candidate with no ruling fails no sweep (A8; the gate's
    review rules it, A10 line 4), so the step's own change set fails step 3 only on a hit of
    searches 1 to 3, which fails the real gate too: such a hit is named here, not hidden (02's
    build question 48, rewritten after round 2's completeness review)."""
    source = clone.path / SWEPT
    original = source.read_text(encoding="utf-8")
    assert SWEPT not in (clone.path / LIST).read_text(encoding="utf-8")
    base = clone.run_git("rev-parse", "HEAD")
    rulings = clone.path / RULINGS
    baseline = rulings.read_text(encoding="utf-8") if rulings.exists() else ""
    try:
        # Step 1: a TODO under src, off the waiting list; committed; the sweep fails naming it.
        source.write_text(original + "# TODO the walk of AC-12\n", encoding="utf-8", newline="\n")
        clone.run_git("commit", "--quiet", "--no-verify", "--all", "--message", "walk: a TODO")
        todo_line = len(original.splitlines()) + 1
        first = clone.dev("sweep", STEP_ZERO)
        assert first.returncode == 1, first.stdout + first.stderr
        assert f"sweep.3: {SWEPT}:{todo_line}: TODO" in first.stdout.splitlines(), first.stdout

        # Step 2: the TODO gone; a constant no starting-values table names, ruled a defect.
        clone.run_git("reset", "--quiet", "--hard", "HEAD~1")
        constant = "WALK_LIMIT = 7"
        source.write_text(original + f"{constant}\n", encoding="utf-8", newline="\n")
        write_ruling(clone, baseline, constant, "defect")
        clone.run_git("add", RULINGS)
        clone.run_git("commit", "--quiet", "--no-verify", "--all", "--message", "walk: a defect")
        where = f"{SWEPT}:{len(original.splitlines()) + 1}"
        second = clone.dev("sweep", STEP_ZERO)
        assert second.returncode == 1, second.stdout + second.stderr
        line = f'sweep.5: {where}: candidate "{constant}" is ruled a defect'
        assert line in second.stdout.splitlines(), second.stdout

        # Step 3: the ruling `allowed`, as the gate's review writes it; the sweep passes and lists
        # its candidates.
        write_ruling(clone, baseline, constant, "allowed")
        clone.run_git("commit", "--quiet", "--no-verify", "--all", "--message", "walk: allowed")
        third = clone.dev("sweep", STEP_ZERO)
        assert third.returncode == 0, third.stdout + third.stderr
        assert not any(constant in text for text in third.stdout.splitlines()), third.stdout
    finally:
        clone.run_git("reset", "--quiet", "--hard", base)


def reset_clone(clone: Clone, *created: str) -> None:
    """The scratch clone back at the head it was cloned at, with the walk's new files gone."""
    clone.run_git("reset", "--quiet", "--hard", "origin/HEAD")
    if created:
        clone.run_git("clean", "--quiet", "-d", "--force", "--", *created)


# ----------------------------------------------------------------- AC-1: a fresh clone, set up

# Every tool of 7.4 that `./dev setup` installs at its pin in `uv.lock`, by its name there; `blr` is
# the record's tool, `belllabs-record`, pinned from its public repository at a commit (O-02-11).
TOOLS_OF_7_4 = (
    "ruff", "import-linter", "mypy", "prek", "pytest", "mission-control-db-contract",
    "belllabs-record",
)  # fmt: skip


def make_bare_clone(folder: Path) -> Clone:
    """A scratch clone of the head on which `./dev setup` has not run, with `CI` unset."""
    env = {k: v for k, v in os.environ.items() if k not in {"VIRTUAL_ENV", "CI"}}
    env |= {"DEV_SECOND_PASS": "off", "DEV_LEDGER_DIR": str(folder / "ledger")}
    (folder / "ledger").mkdir()
    subprocess.run(["git", "clone", "--quiet", str(ROOT), str(folder / "clone")], check=True)
    return Clone(folder / "clone", env)


def read_installed(clone: Clone) -> dict[str, str]:
    """Each package of the clone's environment and its version, as `uv pip list` gives them."""
    done = clone.run(find_uv_or_fail(), "pip", "list", "--format", "json")
    assert done.returncode == 0, done.stderr
    return {p["name"].lower(): p["version"] for p in json.loads(done.stdout)}


def test_ac_1_a_fresh_clone_is_set_up_then_checked() -> None:
    """AC-1. A fresh clone is set up, then checked. Proves R-02-37; and, on the head, R-02-6,
    R-02-7, R-02-9, R-02-10, R-02-11, R-02-16, R-02-17, R-02-31, R-02-33."""
    scratch_root = ROOT / ".scratch"
    scratch_root.mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="accept-02-ac1-", dir=scratch_root))
    try:
        walk = make_bare_clone(folder)

        # Step 1: `./dev check` with no hooks installed: refused, saying so.
        refused = walk.dev("check")
        assert refused.returncode == 2, refused.stdout + refused.stderr
        assert "are not installed" in refused.stderr, refused.stderr

        # Step 2: `./dev setup`; both hooks run prek; every tool at its pin.
        done = walk.dev("setup")
        assert done.returncode == 0, done.stdout + done.stderr
        hooks = walk.path / ".git" / "hooks"
        for hook in ("pre-commit", "commit-msg"):
            assert "prek" in (hooks / hook).read_text(encoding="utf-8"), hook
        assert (hooks / "post-commit").is_file(), "the first pass's hook (FV-D186) is not installed"
        lock = tomllib.loads((walk.path / "uv.lock").read_text(encoding="utf-8"))
        pinned = {p["name"].lower(): p.get("version") for p in lock["package"]}
        installed = read_installed(walk)
        for tool in TOOLS_OF_7_4:
            assert tool in pinned, f"uv.lock pins no {tool}"
            assert installed.get(tool) == pinned[tool], f"{tool}: {installed.get(tool)}"
        scripts = walk.path / ".venv" / ("Scripts" if os.name == "nt" else "bin")
        blr = [p for p in scripts.glob("blr*") if p.stem == "blr"]
        assert blr, "blr is not in the clone's environment: uv.lock does not pin it (O-02-11)"

        # Step 3: `./dev check` passes on the head and prints no line.
        checked = walk.dev("check")
        assert checked.returncode == 0, checked.stdout + checked.stderr
        assert checked.stdout == ""
    finally:
        _remove(folder)


# ------------------------------------------------------------- AC-2: every planted violation fires

RUNNER = "tests/enforcers/test_enforcers_fire.py"
PLANTS = ROOT / "tests" / "enforcers"
NEEDS_THE_STACK = {"contract"}  # 7.3: the one enforcer whose rules need the stack (AC-5)
RULES_THAT_NEED_NOTHING = (
    48  # 7.3's table (02's build questions, entry 33), SD-173's three, and MCB-16's features three
)


def test_ac_2_every_planted_violation_fires() -> None:
    """AC-2. Every planted violation fires. Proves R-02-30 and R-02-35's test of every row; and
    the requirement 7.3 gives each rule."""
    # Step 1: the folders `tests/enforcers/<enforcer>/<rule>/`, each with its expected.txt.
    folders = sorted(
        f"{enforcer.name}.{rule.name}"
        for enforcer in PLANTS.iterdir()
        if enforcer.is_dir() and enforcer.name not in NEEDS_THE_STACK | {"__pycache__"}
        for rule in enforcer.iterdir()
        if rule.is_dir() and rule.name != "__pycache__"
    )
    assert len(folders) == RULES_THAT_NEED_NOTHING, folders
    for name in folders:
        enforcer, rule = name.split(".")
        assert (PLANTS / enforcer / rule / "expected.txt").is_file(), name

    # Step 2: file 1, which runs each enforcer with --root on its folder: exit 1, that line alone.
    done = subprocess.run(
        [find_uv_or_fail(), "run", "--no-sync", "pytest", "-q", "-p", "no:cacheprovider", RUNNER],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )  # fmt: skip
    assert done.returncode == 0, done.stdout[-4000:] + done.stderr[-2000:]


# --------------------------------------------------------------- AC-3: a Refs: no registry holds

UNREGISTERED = "walk: a change\n\nRefs: ZZZ-404\n"
REGISTERED = "walk: a change\n\nRefs: MCB-1\n"


def put_blr_on_path(clone: Clone) -> None:
    """The record's tool where the scratch clone's hooks find it: on PATH. `commits.find_blr`
    looks beside the repository, which a clone under `.scratch/` is not (O-02-11's stopgap)."""
    sys.path.append(str(ROOT / "tools" / "quality"))  # after the standard library (_launch.py)
    from commits import find_blr  # the enforcers' folder is not a package

    folder = str(Path(find_blr()).parent)
    clone.env["PATH"] = folder + os.pathsep + clone.env.get("PATH", "")


def test_ac_3_a_commit_whose_refs_names_no_registered_id(clone: Clone) -> None:
    """AC-3. A commit whose `Refs:` names no registered id; and, the family `MCB` registered, one
    whose `Refs:` names a registered id. Proves R-02-34, R-02-37."""
    put_blr_on_path(clone)
    # The registry's untracked snapshot, which the `pre-commit` hook's `./dev check` reads (`./dev
    # setup` writes it; written again here, as CI's `check` job does, so the walk reaches the hook).
    snapshot = clone.dev("docs", "--snapshot")
    assert snapshot.returncode == 0, snapshot.stdout + snapshot.stderr
    walked = "docs/walk-ac-3.md"
    message = clone.path.parent / "message.txt"
    head = clone.run_git("rev-parse", "HEAD")
    try:
        # Step 1: staged, committed through the hooks: the commit-msg hook refuses it.
        (clone.path / walked).write_text("The walk of AC-3.\n", encoding="utf-8", newline="\n")
        clone.run_git("add", walked)
        message.write_text(UNREGISTERED, encoding="utf-8", newline="\n")
        refused = clone.run("git", "commit", "--file", str(message))
        assert refused.returncode != 0, refused.stdout + refused.stderr
        assert "commits.trailers: " in refused.stdout + refused.stderr
        assert clone.run_git("rev-parse", "HEAD") == head

        # Step 2: the same commit with --no-verify, then the range that holds it.
        clone.run_git("commit", "--quiet", "--no-verify", "--file", str(message))
        short = clone.run_git("rev-parse", "--short=7", "HEAD")
        ranged = clone.dev("check", "commits", "HEAD~1..HEAD")
        assert ranged.returncode == 1, ranged.stdout + ranged.stderr
        lines = ranged.stdout.splitlines()
        assert len(lines) == 1 and lines[0].startswith(f"commits.trailers: {short}: "), lines

        # The family MCB is registered: a message naming MCB-1 is accepted, through the hooks.
        clone.run_git("reset", "--quiet", "--soft", "HEAD~1")
        message.write_text(REGISTERED, encoding="utf-8", newline="\n")
        accepted = clone.run("git", "commit", "--file", str(message))
        assert accepted.returncode == 0, accepted.stdout + accepted.stderr
        assert clone.dev("check", "commits", "HEAD~1..HEAD").returncode == 0
    finally:
        message.unlink(missing_ok=True)
        reset_clone(clone, walked)


# ------------------------------------------------------------ AC-7: the stored result of a walk

CRITERIA_OF_01 = tuple(f"AC-{n}" for n in range(1, 15))
STORED_01 = ROOT / "evidence" / "acceptance" / "01-architecture.json"


def test_ac_7_accept_01_architecture_stores_its_result_as_data() -> None:
    """AC-7. `./dev accept 01-architecture` stores its result as data. Proves R-02-47, R-02-51.

    In the working tree that owns the stack, never in a scratch clone: 01's walks start and stop
    that tree's stack (7.4: the stack and its `local.env` belong to the tree with `main`), and a
    clone would take itself for the stack's tree (round 2's testing finding 1). The evidence file
    the walk overwrites is put back as it was. The walk judges the file's form and its agreement
    with the exit and with `built.toml`, not 01's outcomes, which are 01's."""
    # Refused, before anything runs, unless the running stack is this tree's: a plain clone would
    # take itself for the stack's tree, and 01's `./dev up --fresh` would wipe the shared stack
    # (round 3's testing finding 5). Compose labels each container with its working folder.
    label = "com.docker.compose.project.working_dir"
    project = os.environ.get("COMPOSE_PROJECT_NAME", "mission-control-local")
    listed = subprocess.run(
        ["docker", "ps", "--filter", f"label=com.docker.compose.project={project}",
         "--filter", f"label={label}", "--format", f'{{{{.Label "{label}"}}}}'],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    folders = {Path(line).resolve() for line in listed.stdout.splitlines() if line.strip()}
    tree = ROOT.resolve()
    assert folders, f"no running stack's containers are listed: {listed.stderr.strip()}"
    assert all(tree in (f, *f.parents) for f in folders), f"the stack is not this tree's: {folders}"
    before = STORED_01.read_bytes() if STORED_01.is_file() else None
    try:
        done = run_dev("accept", "01-architecture")
        assert done.returncode in (0, 1), done.stdout + done.stderr
        evidence = json.loads(STORED_01.read_text(encoding="utf-8"))
        assert evidence["key"] == "01-architecture"
        command = ["git", "-C", str(ROOT), "rev-parse", "HEAD"]
        head = subprocess.run(command, capture_output=True, text=True, check=True).stdout.strip()
        assert evidence["commit"] == head
        assert evidence["at"] and "release" in evidence
        versions = evidence["versions"]
        for name in ("python", "postgresql", "temporal_server", "contract"):
            assert versions.get(name), f"versions has no {name}: {versions}"
        assert versions["providers"] and all(versions["providers"].values()), versions
        assert [c["id"] for c in evidence["criteria"]] == list(CRITERIA_OF_01)
        built = tomllib.loads((ROOT / "tests/acceptance/built.toml").read_text(encoding="utf-8"))
        for criterion in evidence["criteria"]:
            listed = criterion["id"] in built["01-architecture"]
            expected = ("pass", "fail") if listed else ("not_built",)
            assert criterion["outcome"] in expected, criterion
            assert isinstance(criterion["seconds"], int | float), criterion
        failed = any(c["outcome"] == "fail" for c in evidence["criteria"])
        assert done.returncode == (1 if failed else 0), done.stderr  # 5.11: exit 1 on a fail
    finally:
        if before is None:
            STORED_01.unlink(missing_ok=True)
        else:
            STORED_01.write_bytes(before)


# ------------------------------------------------- AC-9: a change under an unenforced directive

DIRECTIVES = "directives.toml"
BASELINE = "tools/quality/directives-baseline.json"
WAIVER = "FV-D1"  # a decision id of the form A7 asks; the walk's, in a scratch clone only


def write_docs(clone: Clone) -> subprocess.CompletedProcess[str]:
    """`./dev docs` in the clone without `DEV_SPECS_DIR`: the fixture's specifications folder is
    empty, and with it set `./dev docs` checks the provenance page's ids against it (00, A4)."""
    env = {k: v for k, v in clone.env.items() if k != "DEV_SPECS_DIR"}
    return run_dev("docs", env=env, cwd=clone.path)


def choose_touched(clone: Clone) -> tuple[dict[str, object], str]:
    """An unenforced row, and a tracked file only that row of all the unenforced ones governs, by
    the rule's own reading of 5.1's globs (`directives.glob_to_regex`)."""
    sys.path.append(str(ROOT / "tools" / "quality"))  # after the standard library (_launch.py)
    from _enforcer import Context
    from _tree import Tree
    from directives import glob_to_regex

    rows = tomllib.loads((clone.path / DIRECTIVES).read_text(encoding="utf-8"))["directive"]
    unenforced = [r for r in rows if r["state"] == "unenforced"]
    patterns = {str(r["id"]): [glob_to_regex(str(p)) for p in r["paths"]] for r in unenforced}
    tree = Tree(Context(root=clone.path, base=None, step=None))
    for path in tree.files("src", ".py"):
        owners = [r for r in unenforced if any(p.match(path) for p in patterns[str(r["id"])])]
        # A hand-written source under src, never a generated file: a changed wrapper would fail
        # `shells.generated` in step 2's hook, a reason not this walk's (results-6.md).
        if len(owners) == 1 and not {"generated", "wrappers"}.intersection(Path(path).parts):
            return owners[0], path
    raise AssertionError("no tracked file is governed by exactly one unenforced row")


def test_ac_9_a_change_touches_the_paths_of_an_unenforced_directive(clone: Clone) -> None:
    """AC-9. A change touches the paths of an unenforced directive. Proves R-02-35, R-02-36;
    SD-158."""
    put_blr_on_path(clone)  # its step 2 commits through the hooks
    row, path = choose_touched(clone)
    try:
        # Step 1: a file the row governs changed, committed with --no-verify; touched fires.
        source = clone.path / path
        source.write_text(
            "# the walk of AC-9\n" + source.read_text(encoding="utf-8"),
            encoding="utf-8",
            newline="\n",
        )
        clone.run_git("commit", "--quiet", "--no-verify", "--all", "--message", "walk: touched")
        touched = clone.dev("check", "directives", "--base", "HEAD~1")
        assert touched.returncode == 1, touched.stdout + touched.stderr
        line = f"directives.touched: {path}: {row['id']} is unenforced and governs this path"
        assert any(text.startswith(line) for text in touched.stdout.splitlines()), touched.stdout

        # Step 2: that row waived with a decision id, the baseline one lower, the guide written.
        table = (clone.path / DIRECTIVES).read_text(encoding="utf-8")
        start = table.index(f'id = "{row["id"]}"\n')
        end = table.index('waiver = ""\n', start) + len('waiver = ""\n')
        block = table[start:end]
        waived = block.replace('state = "unenforced"', 'state = "waived"')
        waived = waived.replace('waiver = ""', f'waiver = "{WAIVER}"')
        text = table[:start] + waived + table[end:]
        (clone.path / DIRECTIVES).write_text(text, encoding="utf-8", newline="\n")
        baseline = json.loads((clone.path / BASELINE).read_text(encoding="utf-8"))
        lowered = json.dumps({"unenforced": baseline["unenforced"] - 1}) + "\n"
        (clone.path / BASELINE).write_text(lowered, encoding="utf-8", newline="\n")
        written = write_docs(clone)
        assert written.returncode == 0, written.stdout + written.stderr
        clone.run_git("add", DIRECTIVES, BASELINE, "AGENTS.md")
        message = f"walk: waive {row['id']}\n\nRefs: MCB-6\n"
        committed = clone.run("git", "commit", "--message", message)
        assert committed.returncode == 0, committed.stdout + committed.stderr
        # Against the commit before step 1: one change that touches the governed path and waives
        # its row passes `touched` (A7 rule 6), not only `keys`, `count` and `waived`.
        passed = clone.dev("check", "directives", "--base", "HEAD~2")
        assert passed.returncode == 0, passed.stdout + passed.stderr
    finally:
        reset_clone(clone)

    # Step 3: on the head, the block is the rendered table; one character changed fails `guide`.
    sys.path.append(str(ROOT / "tools" / "quality"))  # after the standard library (_launch.py)
    from directives import check_keys, parse_rows, read_block, render_guide

    table = (clone.path / DIRECTIVES).read_text(encoding="utf-8")
    rows, refused = check_keys(parse_rows(table, DIRECTIVES))
    assert not refused
    guide = (clone.path / "AGENTS.md").read_text(encoding="utf-8")
    assert read_block(guide) == render_guide(rows)
    try:
        marker = "| --- | --- | --- | --- | --- |\n"
        assert guide.count(marker) == 1
        changed = guide.replace(marker, marker.replace("| ---", "| -=-", 1))
        (clone.path / "AGENTS.md").write_text(changed, encoding="utf-8", newline="\n")
        broken = clone.dev("check", "directives")
        assert broken.returncode == 1, broken.stdout + broken.stderr
        lines = broken.stdout.splitlines()
        assert any(t.startswith("directives.guide: AGENTS.md: ") for t in lines), broken.stdout
    finally:
        reset_clone(clone)


# ------------------------------------------------- AC-10: a home without its entry; a stale map

MODULES = ".sdlc/modules.json"
NEW_HOME = "src/mission_control/application/delivery/view_builder.py"  # a home of 7.1, not built
NEW_ENTRY = {
    "name": "View builder",
    "specification": "07-record",
    "layer": "application",
    "paths": [NEW_HOME],
    "purpose": "The walk of AC-10's home",
    "tests": ["tests/acceptance/test_07_record.py"],
    "verify": ["./dev check"],
}


def test_ac_10_a_home_without_its_entry_and_a_code_map_left_stale(clone: Clone) -> None:
    """AC-10. A home without its entry, and a code map left stale. Proves R-02-6, R-02-53."""
    assert not (clone.path / NEW_HOME).exists()
    assert not is_covered(read_entries(clone), NEW_HOME)
    try:
        # Step 1: the home, added, with no entry: `names.module` names its file.
        home = clone.path / NEW_HOME
        home.parent.mkdir(parents=True, exist_ok=True)
        home.write_text('"""The walk of AC-10."""\n', encoding="utf-8", newline="\n")
        clone.run_git("add", NEW_HOME)
        named = clone.dev("check", "names")
        assert named.returncode == 1, named.stdout + named.stderr
        line = f"names.module: {NEW_HOME}: covered by no entry of {MODULES}"
        assert named.stdout.splitlines() == [line], named.stdout

        # Step 2: its entry, with every key of 5.2; the code map not written: `documents.map`.
        entries = json.loads((clone.path / MODULES).read_text(encoding="utf-8"))
        text = json.dumps([*entries, NEW_ENTRY], indent=2, ensure_ascii=False) + "\n"
        (clone.path / MODULES).write_text(text, encoding="utf-8", newline="\n")
        stale = clone.dev("docs", "--check")
        assert stale.returncode == 1, stale.stdout + stale.stderr
        map_line = f"documents.map: docs/CODE-MAP.md: not what ./dev docs writes from {MODULES}"
        assert stale.stdout.splitlines() == [map_line], stale.stdout

        # Step 3: `./dev docs`, then the check passes.
        written = write_docs(clone)
        assert written.returncode == 0, written.stdout + written.stderr
        fresh = clone.dev("docs", "--check")
        assert fresh.returncode == 0, fresh.stdout + fresh.stderr
    finally:
        reset_clone(clone, "src/mission_control/application/delivery")


# ------------------------------------------------------- AC-11: the three briefs of a review

WALK_ISSUE = "MCB-990"
OTHER_ISSUE = "MCB-991"
WALK_SPEC = """# Specification 99, the walk of AC-11

<a id="s1-walk"></a>
## 1. The one section

The walk's section, which every brief holds in full.
"""
WALK_PARTS = (
    "Goal", "Works first", "Then complete", "Specification", "Requirements", "Decisions", "Reads",
    "Refactors in place", "Blocked by", "Budget", "Done when", "Provenance",
)  # fmt: skip
TOUCHED = "docs/walk-ac-11.md"


def write_walk_workspace(specs: Path) -> str:
    """A specification with one section, and an issue naming it with every part of 7.5's table
    but "Completion". The issue's text."""
    (specs / "mc").mkdir(parents=True, exist_ok=True)
    (specs / "mc" / "99-walk.md").write_text(WALK_SPEC, encoding="utf-8", newline="\n")
    parts = []
    for part in WALK_PARTS:
        body = "[99, 1](../../mc/99-walk.md#s1-walk)" if part == "Specification" else "The walk."
        parts.append(f"## {part}\n\n{body}\n")
    text = f"# {WALK_ISSUE}: the walk of AC-11\n\n" + "\n".join(parts)
    (specs / "issues" / "walk").mkdir(parents=True, exist_ok=True)
    issue = specs / "issues" / "walk" / f"{WALK_ISSUE}-the-walk.md"
    issue.write_text(text, encoding="utf-8", newline="\n")
    return text


def test_ac_11_dev_review_writes_the_three_briefs(clone: Clone) -> None:
    """AC-11. `./dev review` writes the three briefs. Proves R-02-42, R-02-54, R-02-56; the briefs
    of R-02-41."""
    specs, ledger = Path(clone.env["DEV_SPECS_DIR"]), Path(clone.env["DEV_LEDGER_DIR"])
    issue_text = write_walk_workspace(specs)
    commits = []
    try:
        # Step 2: two commits of the issue, and between them one of another, on one same file.
        for n, refs in enumerate((WALK_ISSUE, OTHER_ISSUE, WALK_ISSUE), start=1):
            (clone.path / TOUCHED).write_text(f"Line {n}.\n", encoding="utf-8", newline="\n")
            clone.run_git("add", TOUCHED)
            message = f"walk: commit {n}\n\nRefs: {refs}\n"
            clone.run_git("commit", "--quiet", "--no-verify", "--message", message)
            commits.append(clone.run_git("rev-parse", "HEAD"))
        status_before = clone.run_git("status", "--porcelain")

        # Step 3: the review's briefs.
        done = clone.dev("review", WALK_ISSUE)
        assert done.returncode == 0, done.stdout + done.stderr
        folder = ledger / "claude" / "build" / WALK_ISSUE
        own, other = [commits[0], commits[2]], commits[1]
        for review in ("clean-code", "completeness", "testing"):
            brief = (folder / f"brief-{review}.md").read_text(encoding="utf-8")
            assert issue_text.strip() in brief, review
            assert "The walk's section, which every brief holds in full." in brief, review
            where = [brief.index(f"commit {c}") for c in own]
            assert where == sorted(where), review
            assert f"commit {other}" not in brief, review
            assert "Line 3." in brief, review  # the present text of the file they touched
            assert f"findings-{review}-1.md" in brief, review
            for question in QUESTIONS[review][1]:  # its review's questions, A9's table
                assert question in brief, (review, question)
        assert not (ledger / "codex").exists()
        assert clone.run_git("status", "--porcelain") == status_before

        # The rounds (A9 steps 5 and 6): round 2 refused while a finding has no disposition; then
        # written for the review whose finding was patched alone; a fourth round refused.
        (folder / "findings-testing-1.md").write_text("1. a.py:1: a finding\n", encoding="utf-8")
        refused = clone.dev("review", WALK_ISSUE)
        assert refused.returncode == 2 and "testing-1-1" in refused.stderr, refused.stderr
        dispositions = folder / "dispositions.md"
        dispositions.write_text("- testing-1-1: patched\n", encoding="utf-8")
        for brief in folder.glob("brief-*.md"):
            brief.unlink()
        second = clone.dev("review", WALK_ISSUE)
        assert second.returncode == 0, second.stdout + second.stderr
        assert sorted(p.name for p in folder.glob("brief-*.md")) == ["brief-testing.md"]
        for round_number in (2, 3):
            text = f"1. a.py:{round_number}: a finding\n"
            (folder / f"findings-testing-{round_number}.md").write_text(text, encoding="utf-8")
            with dispositions.open("a", encoding="utf-8") as file:
                file.write(f"- testing-{round_number}-1: patched\n")
        fourth = clone.dev("review", WALK_ISSUE)
        assert fourth.returncode == 2 and "fourth" in fourth.stderr, fourth.stderr
    finally:
        reset_clone(clone, TOUCHED)
        shutil.rmtree(specs / "mc", ignore_errors=True)
        shutil.rmtree(specs / "issues", ignore_errors=True)
        shutil.rmtree(ledger / "claude", ignore_errors=True)
