"""The acceptance walks of specification 00, the canon as law and where provenance is (its 18.3).

Run by `./dev accept 00-canon-and-provenance`. The seam is the build's command line on a repository
tree (18.1): `./dev canon pull`, `./dev check canon`, `./dev why`, `./dev docs` and `./dev search`,
run through the shim as a session runs them, on real files. A walk that needs a research workspace
makes one: the fixture workspace of `tests/acceptance/data/00-canon-and-provenance/workspace/`,
copied into a temporary folder, made a Git repository and committed; the fixture repository tree of
`repository/` beside it is made one too. Nothing is written in this clone, in the real research
workspace or in the real specifications. Only the criteria `tests/acceptance/built.toml` lists are
walked; the others are `not_built` until the issue that closes them (AC-1's step 7 and AC-4 need
`./dev docs`, which MCB-6 builds).
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]

# 00's acceptance criteria, in the order of its 18.3. A literal: `./dev accept` reads it unimported.
CRITERIA = ("AC-1", "AC-2", "AC-3", "AC-4")

DATA = ROOT / "tests" / "acceptance" / "data" / "00-canon-and-provenance"
SPECS_DIR = DATA / "specs-workspace" / "specs"
EXPECTED = DATA / "why-expected"
# The page of AC-3's step 5, as a session names a page of the repository: from the repository's top.
PAGE = "tests/acceptance/data/00-canon-and-provenance/why-page.md"

CANON_IN_WORKSPACE = "interviews/sessions/FV-S1/synthesis/canon"
CARDS_IN_WORKSPACE = "interviews/features/mc"
# 5.2: the ten files copied from the workspace, and the two the pull makes; then the record.
# Written here as 5.2 writes them, not taken from `names.FILES`: the walk holds the pull's record
# to the specification independently of the code it walks.
COPIED = (
    "glossary.yaml", "fields.yaml", "state-machines.yaml", "procedures.yaml", "modules.yaml",
    "closed-sets.yaml", "events.yaml", "operations.yaml", "data.yaml", "objects.map.yaml",
)  # fmt: skip
TWELVE = (*COPIED, "cards.yaml", "retired.yaml")
RECORD = "canon/SOURCE.toml"
# What derives from canon/ in the fixture tree: the table of its one listed machine (A5),
# feature_keys.py (A6) and retired-names.toml (A7).
DERIVED = (
    "tests/tables/machines/directive_table_row.toml",
    "src/mission_control/domain/surface/feature_keys.py",
    "tools/quality/retired-names.toml",
)
# The fixture page's rows of section 4, as the page writes them (5.9).
RETIRED_ROWS = [
    {
        "retired": "Mission (for what is launched)",
        "written_instead": "workflow; one execution is a run",
        "decided_by": "FV-D8",
    },
    {
        "retired": "Coordinator (the role)",
        "written_instead": "Mission Control agent",
        "decided_by": "FV-D123",
    },
    {
        "retired": "Harness Execution, execution, thread (inside a workflow), lane session",
        "written_instead": "agent session",
        "decided_by": "FV-D157",
    },
]
CARD_KEYS = ["mc.run-control", "mc.sandbox-lab"]
# 5.6's examples (AC-3, step 2), each with its expected file (`:` written `_` in the name).
WHY_EXAMPLES = (
    "FV-D130", "ST-91", "SD-158", "EX-7", "T2-D5", "R-02-15",
    "O-02-1", "01:AC-5", "02:A7", "01:R-B", "MCB-1",
)  # fmt: skip
# AC-3, step 4: a decision whose rows together pass 6,000 characters, with its expected file: the
# rows that fit and the cut line, whose count, path and line the file holds.
WHY_LONG = "FV-D120"
WHY_LIMIT = 6000  # 00, 14.6
FAMILIES = "EX, SG, SN, TO, CP, EH, RT, EM, PG, KS, LV, OF, RQ"


def run_dev(*args: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """`./dev`, through its shim, as a session runs it: `dev`, or `dev.ps1` with no `sh`."""
    command = ["sh", "./dev"] if shutil.which("sh") else ["pwsh", "-NoProfile", "-File", "dev.ps1"]
    return subprocess.run(
        [*command, *args], cwd=ROOT, env=env,
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )  # fmt: skip


def run_git(where: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(where), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )  # fmt: skip
    assert done.returncode == 0, f"git {' '.join(args)}: {done.stdout}{done.stderr}"
    return done.stdout.strip()


def make_base_env() -> dict[str, str]:
    """This process's environment, without the settings a walk sets itself."""
    dropped = {"VIRTUAL_ENV", "CI", "DEV_CANON_DIR", "DEV_SPECS_DIR"}
    env = {k: v for k, v in os.environ.items() if k not in dropped}
    env |= {
        "GIT_AUTHOR_NAME": "acceptance walk",
        "GIT_AUTHOR_EMAIL": "walk@example.invalid",
        "GIT_COMMITTER_NAME": "acceptance walk",
        "GIT_COMMITTER_EMAIL": "walk@example.invalid",
    }
    return env


def make_repository(source: Path, target: Path, message: str) -> None:
    """A copy of a fixture folder, made a Git repository and committed (18.1). A fixture's
    `_dot_generated/` is the copy's `.generated/`: no clone tracks a folder `.generated/` (02's
    `secrets.committed`), so the fixture keeps it under another name, as the planted violations
    do."""
    shutil.copytree(source, target)
    if (target / "_dot_generated").is_dir():
        (target / "_dot_generated").rename(target / ".generated")
    run_git(target, "init", "--quiet")
    run_git(target, "add", "--all")
    run_git(target, "commit", "--quiet", "--message", message)


def read_bytes(tree: Path) -> dict[str, bytes]:
    """Every file of a tree outside `.git`, path -> bytes: what "changes no file" compares."""
    return {
        p.relative_to(tree).as_posix(): p.read_bytes()
        for p in sorted(tree.rglob("*"))
        if p.is_file() and ".git" not in p.relative_to(tree).parts
    }


def read_front_matter(text: str) -> dict[str, object]:
    lines = text.splitlines()
    end = lines.index("---", 1)
    return yaml.safe_load("\n".join(lines[1:end]))


@dataclass
class Walk:
    workspace: Path  # the fixture research workspace, a Git repository
    tree: Path  # the fixture repository tree, a Git repository
    env: dict[str, str]  # DEV_CANON_DIR set to the workspace's canon folder
    pulled: subprocess.CompletedProcess[str]  # step 2's `./dev canon pull`

    def pull(self) -> subprocess.CompletedProcess[str]:
        return run_dev("canon", "pull", "--root", str(self.tree), env=self.env)

    def check_canon(self) -> subprocess.CompletedProcess[str]:
        return run_dev("check", "canon", "--root", str(self.tree), env=self.env)

    def commit_pull(self, done: subprocess.CompletedProcess[str]) -> None:
        """Commit what the pull staged with the message it printed, as the session does (A3,
        step 7): a pull is a commit of its own, so the next pull finds an index with nothing
        staged. `Refs:` filled as A3 says when no issue asks for the pull."""
        message = read_message(done)
        assert message.endswith("Refs:"), done.stdout
        run_git(self.tree, "commit", "--quiet", "--message", f"{message} none canon pull")


def read_message(done: subprocess.CompletedProcess[str]) -> str:
    """The commit message the pull printed: what follows the paths it wrote and a blank line."""
    _paths, _blank, message = done.stdout.partition("\n\n")
    return message.rstrip("\n")


def read_printed_paths(done: subprocess.CompletedProcess[str]) -> list[str]:
    return done.stdout.partition("\n\n")[0].splitlines()


def pull_into_tree(folder: Path) -> Walk:
    """AC-1, steps 1 and 2: the fixture workspace a Git repository, committed, and
    `DEV_CANON_DIR` its canon's folder; then `./dev canon pull` in the fixture repository tree."""
    workspace, tree = folder / "workspace", folder / "repository"
    make_repository(DATA / "workspace", workspace, "fixture research workspace")
    make_repository(DATA / "repository", tree, "fixture repository tree")
    env = make_base_env() | {"DEV_CANON_DIR": str(workspace / CANON_IN_WORKSPACE)}
    walk = Walk(workspace, tree, env, pulled=subprocess.CompletedProcess([], 0, "", ""))
    walk.pulled = walk.pull()
    return walk


def run_docs(tree: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """`./dev docs` on a repository tree (02's, with what 00's 12.2 adds; built by MCB-6)."""
    return run_dev("docs", "--root", str(tree), env=env)


# ------------------------------------------------------------------------- AC-1: a pull


def test_ac_1_a_pull_from_a_research_workspace(tmp_path: Path) -> None:
    """AC-1. A pull from a research workspace. Proves R-00-1, R-00-2, R-00-3, R-00-11, R-00-37,
    R-00-40, R-00-41, R-00-42, R-00-48."""
    walk = pull_into_tree(tmp_path)
    done, tree = walk.pulled, walk.tree
    assert done.returncode == 0, done.stdout + done.stderr

    # After step 2: canon/ holds exactly the twelve files and SOURCE.toml.
    assert sorted(p.name for p in (tree / "canon").iterdir()) == sorted([*TWELVE, "SOURCE.toml"])
    source = walk.workspace / CANON_IN_WORKSPACE
    for name in COPIED:
        assert (tree / "canon" / name).read_bytes() == (source / name).read_bytes(), name
    cards = yaml.safe_load((tree / "canon" / "cards.yaml").read_text(encoding="utf-8"))["cards"]
    assert [card["key"] for card in cards] == CARD_KEYS
    for card in cards:
        path = f"{CARDS_IN_WORKSPACE}/{card['key']}.md"
        assert card["path"] == path
        text = (walk.workspace / path).read_text(encoding="utf-8")
        assert card["front_matter"] == read_front_matter(text), card["key"]
        assert list(card["front_matter"]) == list(read_front_matter(text)), "the card's own order"
    retired = yaml.safe_load((tree / "canon" / "retired.yaml").read_text(encoding="utf-8"))
    assert retired["rows"] == RETIRED_ROWS
    record = tomllib.loads((tree / RECORD).read_text(encoding="utf-8"))
    assert record["commit"] == run_git(walk.workspace, "rev-parse", "HEAD")
    assert record["date"] == run_git(walk.workspace, "show", "-s", "--format=%cI", "HEAD")
    hashes = {
        name: "sha256:" + hashlib.sha256((tree / "canon" / name).read_bytes()).hexdigest()
        for name in TWELVE
    }
    assert record["files"] == hashes

    # The derived files are written: the one listed machine's table, the two cards' keys, the
    # retired names.
    table = tomllib.loads((tree / DERIVED[0]).read_text(encoding="utf-8"))
    assert table["machine"] == "directive table row"
    assert table["states"] == ["enforced", "unenforced", "waived"]
    keys = (tree / DERIVED[1]).read_text(encoding="utf-8")
    assert all(f'    "{key}",\n' in keys for key in CARD_KEYS), keys
    names = tomllib.loads((tree / DERIVED[2]).read_text(encoding="utf-8"))
    assert {row["word"] for row in names["retired"]} >= {"mission", "execution", "thread"}

    # The index holds exactly those files staged, and the printed message begins `canon: pull`.
    written = sorted([*(f"canon/{name}" for name in TWELVE), RECORD, *DERIVED])
    staged = sorted(run_git(tree, "diff", "--cached", "--name-only").splitlines())
    assert staged == written
    assert sorted(read_printed_paths(done)) == written
    assert read_message(done).startswith("canon: pull "), done.stdout
    after_step_2 = tmp_path / "after-step-2"
    shutil.copytree(tree, after_step_2)  # for step 7
    derived_at_step_2 = {path: (tree / path).read_bytes() for path in DERIVED}

    # Step 3: `./dev check canon` exits 0.
    checked = walk.check_canon()
    assert checked.returncode == 0, checked.stdout + checked.stderr
    assert checked.stdout == ""

    # Step 4: the pull again. The pull of step 2 is committed first (Walk.commit_pull).
    walk.commit_pull(done)
    commit = run_git(walk.workspace, "rev-parse", "HEAD")
    again = walk.pull()
    assert again.returncode == 0, again.stdout + again.stderr
    assert again.stdout == f"canon pull: canon/ is at {commit}; nothing to pull\n"

    # Step 5: a file of the workspace's canon changed and not committed.
    changed = walk.workspace / CANON_IN_WORKSPACE / "events.yaml"
    original = changed.read_bytes()
    changed.write_bytes(original + b"- {name: run.finished}\n")
    before = read_bytes(tree)
    refused = walk.pull()
    assert refused.returncode == 1, refused.stdout + refused.stderr
    assert refused.stdout == (
        f"canon pull: {CANON_IN_WORKSPACE}/events.yaml: uncommitted change in the research"
        " workspace; commit it or run the pull from a clean tree\n"
    )
    assert read_bytes(tree) == before
    assert run_git(tree, "status", "--porcelain") == ""

    # Step 6: restore it; one card's cell `actor: user`, committed; the pull.
    changed.write_bytes(original)
    card = walk.workspace / CARDS_IN_WORKSPACE / "mc.sandbox-lab.md"
    text = card.read_text(encoding="utf-8")
    card.write_text(text.replace("{actor: person,", "{actor: user,", 1), encoding="utf-8")
    run_git(walk.workspace, "commit", "--quiet", "--all", "--message", "a card's cell: actor user")
    broken = walk.pull()
    assert broken.returncode == 1, broken.stdout + broken.stderr
    assert broken.stdout == (
        'cards: interviews/features/mc/mc.sandbox-lab.md:17: actor "user" is not one of'
        " person, agent, run, service\n"
    )
    assert read_bytes(tree) == before
    assert run_git(tree, "status", "--porcelain") == ""

    # Step 7: in a copy of the tree after step 2, with DEV_CANON_DIR unset and the derived files
    # deleted, `./dev docs` writes them byte for byte as step 2 wrote them.
    for path in DERIVED:
        (after_step_2 / path).unlink()
    docs = run_docs(after_step_2, make_base_env())
    for path in DERIVED:
        assert (after_step_2 / path).is_file(), f"{path}\n{docs.stdout}{docs.stderr}"
        assert (after_step_2 / path).read_bytes() == derived_at_step_2[path], path


# ------------------------------------------------------------- AC-2: a hand edit of canon/


def test_ac_2_a_hand_edit_of_canon_is_refused(tmp_path: Path) -> None:
    """AC-2. A hand edit of `canon/`. Proves R-00-4, R-00-10."""
    walk = pull_into_tree(tmp_path)
    assert walk.pulled.returncode == 0, walk.pulled.stdout + walk.pulled.stderr
    walk.commit_pull(walk.pulled)
    canon = walk.tree / "canon"

    # Step 1: one byte of canon/data.yaml changed.
    data = canon / "data.yaml"
    original = data.read_bytes()
    edited = original.replace(b"tick record", b"tick recorD", 1)
    assert sum(a != b for a, b in zip(original, edited, strict=True)) == 1
    data.write_bytes(edited)
    checked = walk.check_canon()
    assert checked.returncode == 1, checked.stdout + checked.stderr
    assert checked.stdout == (
        "canon.source: canon/data.yaml: its SHA-256 is not the one canon/SOURCE.toml records;"
        " canon/ changes only by ./dev canon pull\n"
    )

    # Step 2: restored; the workspace's dropped.yaml copied into canon/.
    data.write_bytes(original)
    shutil.copyfile(walk.workspace / CANON_IN_WORKSPACE / "dropped.yaml", canon / "dropped.yaml")
    checked = walk.check_canon()
    assert checked.returncode == 1, checked.stdout + checked.stderr
    assert checked.stdout == (
        "canon.source: canon/dropped.yaml: canon/SOURCE.toml does not list this file\n"
    )

    # Step 3: removed; canon/events.yaml deleted. With both rules in the enforcer, canon.name cannot
    # run on a canon that lacks a file (A1 step 1), so the enforcer exits 2 with both lines (00's
    # build questions, entry 14, answered by John on 2026-11-30: A1's reading).
    (canon / "dropped.yaml").unlink()
    (canon / "events.yaml").unlink()
    checked = walk.check_canon()
    assert checked.returncode == 2, checked.stdout + checked.stderr
    assert checked.stdout == (
        "canon.source: canon/events.yaml: listed in canon/SOURCE.toml and missing\n"
        "canon.name: canon/events.yaml: missing; run ./dev canon pull\n"
    )

    # Step 4: the pull, then the check, which exits 0.
    pulled = walk.pull()
    assert pulled.returncode == 0, pulled.stdout + pulled.stderr
    checked = walk.check_canon()
    assert checked.returncode == 0, checked.stdout + checked.stderr
    assert checked.stdout == ""


# ---------------------------------------------------------- AC-3: `./dev why` for each form


def test_ac_3_why_for_each_form_of_id() -> None:
    """AC-3. `./dev why` for each form of id. Proves R-00-29, R-00-30, R-00-31, R-00-34."""
    # Step 1: DEV_SPECS_DIR is the fixture specifications' workspace.
    env = make_base_env() | {"DEV_SPECS_DIR": str(SPECS_DIR)}

    # Step 2: each example of 5.6 prints exactly its expected file and exits 0.
    for ident in WHY_EXAMPLES:
        done = run_dev("why", ident, env=env)
        assert done.returncode == 0, f"{ident}: {done.stdout}{done.stderr}"
        expected = (EXPECTED / f"{ident.replace(':', '_')}.txt").read_bytes().decode("utf-8")
        assert done.stdout == expected.replace("\r\n", "\n"), ident

    # Step 3: the bare ids, a family that is no form, a bare session decision, an id that does not
    # resolve, and a word that is no id: each exits 1 with its lines of 5.6.
    refused = {
        "AC-5": ["why: AC-5 names a criterion of a specification; write it <kk>:AC-5"],
        "A7": ["why: A7 names an algorithm of a specification; write it <kk>:A7"],
        "C-5": [
            "why: C-5 is no form of id that ./dev why reads; write a ruling <kk>:C-5",
            f"why: a question's family is one of {FAMILIES}",
        ],
        "D-116": [
            "why: D-116 is read with its session; name the session beside it, as law 8 writes"
            ' "VER-S1, D-116"'
        ],
        "FV-D9999": ["why: FV-D9999 does not resolve"],
        "hello": [
            "why: hello is no form of id that ./dev why reads; write a ruling <kk>:hello",
            f"why: a question's family is one of {FAMILIES}",
        ],
    }
    for ident, lines in refused.items():
        done = run_dev("why", ident, env=env)
        assert done.returncode == 1, f"{ident}: {done.stdout}{done.stderr}"
        assert done.stdout.splitlines() == lines, ident

    # Step 4: a decision whose rows pass 6,000 characters: at most 6,000, exactly its expected
    # file, which ends with the cut line.
    done = run_dev("why", WHY_LONG, env=env)
    assert done.returncode == 0, done.stdout + done.stderr
    assert len(done.stdout) <= WHY_LIMIT, len(done.stdout)
    expected = (EXPECTED / f"{WHY_LONG}.txt").read_bytes().decode("utf-8")
    assert done.stdout == expected.replace("\r\n", "\n"), done.stdout[-300:]

    # Step 5: a page that names FV-D130 (line 3) and FV-D9999 (line 5).
    done = run_dev("why", "--page", PAGE, env=env)
    assert done.returncode == 1, done.stdout + done.stderr
    assert done.stdout == f"why: {PAGE}:5: FV-D9999 does not resolve\n"

    # Step 6: DEV_SPECS_DIR unset.
    done = run_dev("why", "FV-D130", env=make_base_env())
    assert done.returncode == 2, done.stdout + done.stderr


# ------------------------------------------------------------ AC-4: a word of the canon


def test_ac_4_a_word_of_the_canon_by_search(tmp_path: Path) -> None:
    """AC-4. A word of the canon, by search. Proves R-00-33."""
    walk = pull_into_tree(tmp_path)
    assert walk.pulled.returncode == 0, walk.pulled.stdout + walk.pulled.stderr

    # Step 1: `./dev docs`. 18.3 asks nothing of its exit, as AC-1 step 7 does not: the fixture
    # tree lacks 02's other sources of `./dev docs` (00's build questions, entry 15).
    run_docs(walk.tree, make_base_env())

    # Step 2: `./dev search "blob states"`: the closed set's row, with its members and its ids.
    result = search_one(walk.tree, "blob states", "canon/closed-sets.yaml#blob states")
    assert result[0].split("] ", 1)[0].endswith("[closed set"), result
    assert any("present, deleted, lost" in line for line in result[1:]), result
    assert result[-1] == "Decided by: FV-D110", result

    # A field's row has the path 7.3 gives it, `canon/fields.yaml#<object> . <name>`, and the
    # type of its family; a row with no `decided_by` says so on its last line.
    result = search_one(walk.tree, "data class", "canon/fields.yaml#Blob (row) . data class")
    assert result[0].split("] ", 1)[0].endswith("[contract field"), result
    assert result[-1] == "Decided by: none", result


def search_one(tree: Path, words: str, path: str) -> list[str]:
    """`./dev search <words>` on a tree: the lines of the result whose path is `path`, its first
    line and each line after it, stripped."""
    done = run_dev("search", words, "--root", str(tree), env=make_base_env())
    assert done.returncode == 0, done.stdout + done.stderr
    results: list[list[str]] = []
    for line in done.stdout.splitlines():
        if re.match(r"\d+\. ", line):
            results.append([line])
        elif results:
            results[-1].append(line.strip())
    found = [result for result in results if f"({path})" in result[0]]
    assert found, done.stdout
    return found[0]
