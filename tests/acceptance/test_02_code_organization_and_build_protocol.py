"""The acceptance walks of specification 02, code organization and the build protocol (its 18.3).

Run by `./dev accept 02-code-organization-and-build-protocol`. A walk that changes a file or makes a
commit does it in a scratch clone of the head, after `./dev setup`, and never in the working clone
(18.1); `DEV_LEDGER_DIR` and `DEV_SPECS_DIR` point at temporary folders, so that the hooks of the
scratch clone write nothing into the real ledger. Only the criteria `tests/acceptance/built.toml`
lists are walked; the others are `not_built` until the issue that closes them.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tempfile
import tomllib
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest

from mission_control_db_contract import install
from mission_control_db_contract.check import RULES
from mission_control_db_contract.cut import SPINE
from mission_control_db_contract.disposable import (
    GENERATED,
    disposable_database,
    find_superuser_url,
    replace_database,
)
from mission_control_db_contract.install import find_newest_version, install_from, parse_version
from mission_control_db_contract.prove import find_version_before, read_catalog_fingerprint
from mission_control_db_contract.sources import LOGINS, read_source_version

# 02's acceptance criteria, in the order of its 18.3. A literal: `./dev accept` reads it unimported.
CRITERIA = (
    "AC-1", "AC-2", "AC-3", "AC-4", "AC-5", "AC-6", "AC-7",
    "AC-8", "AC-9", "AC-10", "AC-11", "AC-12", "AC-13",
)  # fmt: skip

ROOT = Path(__file__).resolve().parents[2]
LIST = "tools/quality/waiting.toml"


class Clone:
    """A scratch clone of the head, with its own environment."""

    def __init__(self, path: Path, env: dict[str, str]) -> None:
        self.path = path
        self.env = env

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
        """`./dev`, through its shim, as a session runs it: `dev`, or `dev.ps1` with no `sh`."""
        if shutil.which("sh"):
            return self.run("sh", "./dev", *args)
        return self.run("pwsh", "-NoProfile", "-File", "dev.ps1", *args)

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


def read_entries(clone: Clone) -> list[dict[str, object]]:
    return tomllib.loads((clone.path / LIST).read_text(encoding="utf-8"))["waiting"]


def is_covered(entries: list[dict[str, object]], path: str) -> bool:
    return any(path == e["path"] or path.startswith(f"{e['path']}/") for e in entries)


def test_ac_8_an_entry_added_is_refused_and_one_removed_passes(clone: Clone) -> None:
    """AC-8. An entry is added to the waiting list; another is removed. Proves R-02-12, R-02-63."""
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
    removed = next(
        e
        for e in read_entries(clone)
        if str(e["path"]).endswith(".md") and (clone.path / str(e["path"])).is_file()
    )
    text = (clone.path / LIST).read_text(encoding="utf-8")
    path, step, owner = removed["path"], removed["step"], removed["owner"]
    block = f'[[waiting]]\npath = "{path}"\nstep = {step}\nowner = "{owner}"\n'
    assert text.count(block) == 1
    (clone.path / LIST).write_text(text.replace(block, ""), encoding="utf-8", newline="\n")
    clone.run_git("rm", "--quiet", str(path))
    clone.run_git("add", LIST)
    committed = clone.run("git", "commit", "--message", "walk: remove an entry and its path")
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


def write_spine_fixture(folder: Path) -> None:
    """The eight files a cut hashes, as fixture files: a walk's cut is thrown away with its clone,
    so what it proves is the cut, not the hashes of the specifications."""
    (folder / "mc").mkdir(parents=True, exist_ok=True)
    for key in SPINE:
        (folder / "mc" / f"{key}.md").write_text(
            f"# {key}: a fixture of the walk\n", encoding="utf-8"
        )


def run_tool(
    *args: str, env: dict[str, str] | None = None, cwd: Path = ROOT
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["uv", "run", "--no-sync", "mc-db-contract", *args], cwd=cwd, env=env,
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )  # fmt: skip


def run_dev(
    *args: str, env: dict[str, str] | None = None, cwd: Path = ROOT
) -> subprocess.CompletedProcess[str]:
    """`./dev`, through its shim, as a session runs it."""
    command = ["sh", "./dev"] if shutil.which("sh") else ["pwsh", "-NoProfile", "-File", "dev.ps1"]
    return subprocess.run(
        [*command, *args], cwd=cwd, env=env,
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )  # fmt: skip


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


def read_login_passwords(connection: psycopg.Connection) -> dict[str, str | None]:
    return dict(connection.execute(LOGIN_PASSWORD, (list(LOGINS),)).fetchall())


def test_ac_5_the_contract_check_on_the_stack_and_on_each_planted_package() -> None:
    """AC-5. Proves R-02-14, R-02-30; SD-26."""
    # Step 1: the contract enforcer, as a session runs it, on the database ./dev up built.
    done = run_dev("check", "contract", "--root", str(ROOT))
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout == ""

    # The enforcer's rules are the contract check's, and each has its planted package.
    listed = subprocess.run(
        ["uv", "run", "--no-sync", "python", "-X", "utf8", "tools/quality/contract.py", "--rules"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=False,
    )  # fmt: skip
    assert tuple(listed.stdout.split()) == RULES, listed.stdout + listed.stderr
    assert sorted(p.name for p in PLANTED.iterdir() if p.is_dir()) == sorted(RULES)

    # Step 2: each planted package, installed into a disposable database of its own; then each
    # planted branch case the same way. Each prints its one line, of its rule.
    branches = sorted(p for p in BRANCHES.iterdir() if p.is_dir())
    for folder in [*(PLANTED / rule for rule in RULES), *branches]:
        planted = run_tool("prove", "--generated", str(folder / "generated"))
        expected = (folder / "expected.txt").read_text(encoding="utf-8")
        assert planted.returncode == 1, (
            f"{folder.name}: exit {planted.returncode}\n{planted.stderr}"
        )
        assert planted.stdout == expected, f"{folder.name}: printed\n{planted.stdout}"
        rule = expected.removeprefix("contract.").split(":", 1)[0]
        assert folder.name == rule or folder.name.startswith(f"{rule}-"), folder.name
    assert {b.name.split("-", 1)[0] for b in branches} <= set(RULES)

    superuser = {**os.environ, "DEV_POSTGRES_URL": find_superuser_url(ROOT)}
    with tempfile.TemporaryDirectory(prefix="ac-5-") as scratch:
        # Each planted generated/ is a hand change: a fresh generate of its sources passes the
        # check, and differs from it.
        for rule in RULES:
            fresh = copy_sources(PLANTED / rule, Path(scratch) / rule)
            generated = run_tool("generate", "--root", str(fresh), env=superuser)
            assert generated.returncode == 0, f"{rule}: {generated.stderr}"
            proven = run_tool("prove", "--generated", str(fresh / "generated"), env=superuser)
            assert (proven.returncode, proven.stdout) == (0, ""), f"{rule}: {proven.stdout}"
            hand = PLANTED / rule / "generated"
            assert any(
                (fresh / "generated" / name).read_bytes() != (hand / name).read_bytes()
                for name in ("roles.sql", "schema.sql")
            ), f"{rule}: its generated/ is what generate writes"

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
    write_spine_fixture(Path(env["DEV_SPECS_DIR"]))
    package = clone.path / PACKAGE

    # Steps 1 and 2: generate twice on unchanged sources; the same bytes, and the committed ones.
    first = run_tool("generate", env=env, cwd=clone.path)
    assert first.returncode == 0, first.stderr
    once = read_tree(package / "generated")
    second = run_tool("generate", env=env, cwd=clone.path)
    assert second.returncode == 0, second.stderr
    assert read_tree(package / "generated") == once
    assert once == read_tree(ROOT / PACKAGE / "generated")

    # Step 3: the next minor version after the head's (1.0.0 when none exists), proven on a
    # disposable database: installed, installed again with nothing changed, and the version
    # before, where there is one, refused naming both.
    newest = find_newest_version(package / "versions")
    if newest is None:
        following = "1.0.0"
    else:
        major, minor, _ = parse_version(newest)
        following = f"{major}.{minor + 1}.0"
    before = find_version_before(package, following)
    cut = run_dev("cut", "schema", following, env=env, cwd=clone.path)
    assert cut.returncode == 0, cut.stdout + cut.stderr
    assert (package / "versions" / following / "schema.sql").is_file()
    assert f"RETURN '{following}';" in (package / "functions" / "contract_version.sql").read_text(
        "utf-8"
    )
    assert f"prove: a second install of {following} changed nothing" in cut.stderr, cut.stderr
    if before is not None:
        refusal = f"the database holds schema version {following}; {before} was asked for"
        assert f"prove: {before} was refused: {refusal}" in cut.stderr, cut.stderr

    # The install's steps 2 and 3 with passwords asked for one login, inside a transaction rolled
    # back at the end (roles are the cluster's): only that login's password is set, and the same
    # version again sets it and changes nothing else.
    version = find_newest_version()
    assert version is not None
    with disposable_database(ROOT) as connection, connection.transaction(force_rollback=True):
        held = read_login_passwords(connection)
        assert install(connection, {"mc_api": "walk-password-one"}, version) == "installed"
        first_set = read_login_passwords(connection)
        assert first_set["mc_api"] != held["mc_api"]
        assert {k: v for k, v in first_set.items() if k != "mc_api"} == {
            k: v for k, v in held.items() if k != "mc_api"
        }
        fingerprint = read_catalog_fingerprint(connection)
        assert install(connection, {"mc_api": "walk-password-two"}, version) == "unchanged"
        second_set = read_login_passwords(connection)
        assert second_set["mc_api"] != first_set["mc_api"]
        assert {k: v for k, v in second_set.items() if k != "mc_api"} == {
            k: v for k, v in held.items() if k != "mc_api"
        }
        assert read_catalog_fingerprint(connection) == fingerprint

    with tempfile.TemporaryDirectory(prefix="ac-6-") as folder:
        # 5.13's two refusals of generate, word for word.
        no_tenant_column = copy_sources(PLANTED / "tenant_key", Path(folder) / "no-tenant-column")
        replace_once(no_tenant_column / "tables" / "lock.sql", "  tenant_id uuid NOT NULL,\n", "")
        refused = run_tool("generate", "--root", str(no_tenant_column), env=env)
        assert refused.returncode == 1, refused.stdout + refused.stderr
        assert refused.stderr == (
            'mc-db-contract generate: declarations.toml: [table.lock]: scope "tenant" and'
            " tables/lock.sql has no tenant_id column\n"
        )
        no_reason = copy_sources(PLANTED / "tenant_key", Path(folder) / "no-reason")
        replace_once(
            no_reason / "declarations.toml",
            '[table.tenant]\nscope = "tenant"\n',
            '[table.tenant]\nscope = "installation"\n',
        )
        refused = run_tool("generate", "--root", str(no_reason), env=env)
        assert refused.returncode == 1, refused.stdout + refused.stderr
        assert refused.stderr == (
            'mc-db-contract generate: declarations.toml: [table.tenant]: scope "installation"'
            " with no reason\n"
        )

        # Step 4: the planted pair, whose later version removes a function of the earlier; then
        # cut's other refusals on it. Each leaves the tree as it was.
        pair = Path(folder) / "package"
        shutil.copytree(CUT_PAIR, pair)
        pristine = read_tree(pair)
        no_specs = {k: v for k, v in env.items() if k != "DEV_SPECS_DIR"}
        refusals = (
            (("cut", "1.1.0"), env, "cut: 1.1.0 lacks the function create_tenant of 1.0.0\n", ""),
            (("cut", "1.0.0"), env, "cut: versions/1.0.0 exists already; a version is cut once\n",
             ""),
            (("cut", "1.1"), env, "",
             "mc-db-contract cut: 1.1 is not a version <major>.<minor>.<patch>\n"),
            (("cut", "1.1.0"), no_specs, "",
             "mc-db-contract cut: DEV_SPECS_DIR is not set: a cut names the specifications it"
             " was cut from\n"),
        )  # fmt: skip
        for args, run_env, stdout, stderr in refusals:
            done = run_tool(*args, "--root", str(pair), env=run_env)
            assert done.returncode == 1, done.stdout + done.stderr
            assert (done.stdout, done.stderr) == (stdout, stderr)
            assert read_tree(pair) == pristine  # a refused cut leaves the tree as it was

        # Rule 5's table and column branches: the pair with create_tenant back, and the later
        # version lacking the table lock, then lacking one column of it.
        tenant_key = PLANTED / "tenant_key"
        for branch, expected in (
            ("table", "cut: 1.1.0 lacks the table lock of 1.0.0\n"),
            ("column", "cut: 1.1.0 lacks the column lock.subject_id of 1.0.0\n"),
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
                replace_once(declarations, '[table.lock]\nscope = "tenant"\nreason = ""\n', "")
                replace_once(
                    declarations,
                    '[read.lock_by_hash]\nlogins = ["mc_api"]\ntables = ["lock"]\n',
                    "",
                )
            else:
                replace_once(later / "tables" / "lock.sql", "  subject_id uuid NOT NULL,\n", "")
            unchanged = read_tree(later)
            done = run_tool("cut", "1.1.0", "--root", str(later), env=env)
            assert (done.returncode, done.stdout) == (1, expected), done.stdout + done.stderr
            assert read_tree(later) == unchanged
