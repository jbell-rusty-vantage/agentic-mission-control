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

import pytest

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
CUT_PAIR = ROOT / "tests" / "acceptance" / "data" / "02" / "cut-removes-a-function"
GENERATED = ROOT / "deployments" / "local" / ".generated"
SPINE = (
    "00-canon-and-provenance", "01-architecture", "02-code-organization-and-build-protocol",
    "03-manifest-and-compiler", "04-launch", "05-engine",
    "06-provider-port-and-deep-agents-adapter", "07-record",
)  # fmt: skip


def read_env_file(path: Path) -> dict[str, str]:
    pairs = (line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines())
    return {
        key: value for key, value in (p for p in pairs if len(p) == 2) if not key.startswith("#")
    }


def stack_superuser_url() -> str:
    """The stack's stock superuser, which makes the walks' disposable databases."""
    from urllib.parse import quote, urlsplit

    admin = urlsplit(read_env_file(GENERATED / "local.env")["MC_DATABASE_URL_ADMIN"])
    password = quote(read_env_file(GENERATED / "postgres.env")["POSTGRES_PASSWORD"], safe="")
    return f"postgresql://postgres:{password}@{admin.hostname}:{admin.port}/postgres"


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


def read_tree(folder: Path) -> dict[str, bytes]:
    return {
        p.relative_to(folder).as_posix(): p.read_bytes()
        for p in sorted(folder.rglob("*"))
        if p.is_file()
    }


def test_ac_5_the_contract_check_on_the_stack_and_on_each_planted_package() -> None:
    """AC-5. Proves R-02-14, R-02-30; SD-26."""
    # Step 1: the contract enforcer on the database ./dev up built.
    done = subprocess.run(
        ["uv", "run", "--no-sync", "python", "-X", "utf8", "tools/quality/contract.py",
         "--root", str(ROOT)],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=False,
    )  # fmt: skip
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout == ""

    # Step 2: each planted package, installed into a disposable database of its own.
    rules = sorted(p.name for p in PLANTED.iterdir() if p.is_dir())
    assert rules == sorted([
        "tenant_policies", "installation_tables", "no_write_grant", "exact_grants",
        "function_owner", "no_bypass", "tenant_key", "schema_owner",
    ])  # fmt: skip
    for rule in rules:
        planted = run_tool("prove", "--generated", str(PLANTED / rule / "generated"))
        expected = (PLANTED / rule / "expected.txt").read_text(encoding="utf-8")
        assert planted.returncode == 1, f"{rule}: exit {planted.returncode}\n{planted.stderr}"
        assert planted.stdout == expected, f"{rule}: printed\n{planted.stdout}"
        assert expected.startswith(f"contract.{rule}: ")


def test_ac_6_generate_gives_the_same_bytes_twice_and_prove_passes(clone: Clone) -> None:
    """AC-6. Proves R-02-14, R-02-28; the order of schema.sql, steps 3 and 4 of the install, and
    rule 5 of the cut (SD-111)."""
    env = clone.env | {"DEV_POSTGRES_URL": stack_superuser_url()}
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

    # Step 3: the next minor version after the head's, proven on a disposable database: installed,
    # installed again with nothing changed, and the version before refused naming both.
    versions = sorted(p.name for p in (package / "versions").iterdir())
    major, minor, _ = (int(n) for n in versions[-1].split("."))
    following = f"{major}.{minor + 1}.0"
    cut = subprocess.run(
        ["sh", "./dev", "cut", "schema", following] if shutil.which("sh")
        else ["pwsh", "-NoProfile", "-File", "dev.ps1", "cut", "schema", following],
        cwd=clone.path, env=env, capture_output=True, text=True, encoding="utf-8", check=False,
    )  # fmt: skip
    assert cut.returncode == 0, cut.stdout + cut.stderr
    assert (package / "versions" / following / "schema.sql").is_file()
    assert f"RETURN '{following}';" in (package / "functions" / "contract_version.sql").read_text(
        "utf-8"
    )

    # Step 4: the planted pair, whose later version removes a function of the earlier.
    with tempfile.TemporaryDirectory(prefix="cut-pair-") as folder:
        pair = Path(folder) / "package"
        shutil.copytree(CUT_PAIR, pair)
        before = read_tree(pair)
        refused = run_tool("cut", "1.1.0", "--root", str(pair), env=env)
        assert refused.returncode == 1, refused.stdout + refused.stderr
        assert refused.stdout == "cut: 1.1.0 lacks the function create_tenant of 1.0.0\n"
        assert read_tree(pair) == before  # a refused cut leaves the tree as it was
