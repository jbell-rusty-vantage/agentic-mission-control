"""Defect: a pull refused at A3 step 2, 3 or 6 changes the index, canon/ or a derived file.

00's AC-1 walks a pull that copies, one that finds nothing to pull, and the refusals of steps 3
(a file of the canon's folder) and 5b; none reaches step 2, an index with staged changes, step 3
for the cards' folder, or step 6, a refusal of a generator after the new canon/ has taken the old
one's place. Each test here runs the real `./dev canon
pull --root` on small Git repositories made in a temporary folder from the fixture workspace and
repository tree of 00's acceptance data, and holds the refusal's line, its exit and every byte of
the tree (02, 7.1 rule 6).
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "tests" / "acceptance" / "data" / "00-canon-and-provenance"
CANON_IN_WORKSPACE = "interviews/sessions/FV-S1/synthesis/canon"
CARDS_IN_WORKSPACE = "interviews/features/mc"
MACHINES_TOML = "tools/canon/machines.toml"
# The fixture's one listed machine, and on line 8 a machine the fixture canon lacks.
MACHINES_LACKING_ONE = (
    "# tools/canon/machines.toml: the machines that get a generated table\n"
    "[[machine]]\n"
    'machine = "directive table row"\n'
    'specification = "02"\n'
    "step = 1\n"
    "\n"
    "[[machine]]\n"
    'machine = "lamp"\n'
    'specification = "00"\n'
    "step = 1\n"
)


def run_git(where: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(where), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
        env=make_env(),
    )  # fmt: skip
    assert done.returncode == 0, f"git {' '.join(args)}: {done.stdout}{done.stderr}"
    return done.stdout.strip()


def make_env(canon_dir: Path | None = None) -> dict[str, str]:
    """This process's environment, without the settings a run sets itself, with a Git identity."""
    dropped = {"VIRTUAL_ENV", "CI", "DEV_CANON_DIR", "DEV_SPECS_DIR"}
    env = {key: value for key, value in os.environ.items() if key not in dropped}
    env |= {
        "GIT_AUTHOR_NAME": "canon pull check",
        "GIT_AUTHOR_EMAIL": "check@example.invalid",
        "GIT_COMMITTER_NAME": "canon pull check",
        "GIT_COMMITTER_EMAIL": "check@example.invalid",
    }
    if canon_dir is not None:
        env["DEV_CANON_DIR"] = str(canon_dir)
    return env


def make_repository(source: Path, target: Path) -> None:
    shutil.copytree(source, target)
    run_git(target, "init", "--quiet")
    run_git(target, "add", "--all")
    run_git(target, "commit", "--quiet", "--message", f"fixture {source.name}")


def make_fixture(folder: Path) -> tuple[Path, Path]:
    """The fixture research workspace and repository tree, each a Git repository, committed."""
    workspace, tree = folder / "workspace", folder / "repository"
    make_repository(DATA / "workspace", workspace)
    make_repository(DATA / "repository", tree)
    return workspace, tree


def run_pull(workspace: Path, tree: Path) -> subprocess.CompletedProcess[str]:
    """`./dev canon pull --root <tree>`, through its shim, with DEV_CANON_DIR the workspace's."""
    shim = ["sh", "./dev"] if shutil.which("sh") else ["pwsh", "-NoProfile", "-File", "dev.ps1"]
    return subprocess.run(
        [*shim, "canon", "pull", "--root", str(tree)],
        cwd=ROOT, env=make_env(workspace / CANON_IN_WORKSPACE),
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )  # fmt: skip


def read_bytes(tree: Path) -> dict[str, bytes]:
    """Every file of a tree outside `.git`, path -> bytes."""
    return {
        path.relative_to(tree).as_posix(): path.read_bytes()
        for path in sorted(tree.rglob("*"))
        if path.is_file() and ".git" not in path.relative_to(tree).parts
    }


def test_a_staged_index_is_refused_and_changes_nothing(tmp_path: Path) -> None:
    """A3 step 2: a pull is a commit of its own, so a staged file refuses it, exit 1."""
    workspace, tree = make_fixture(tmp_path)
    (tree / "notes.txt").write_text("a change the session staged\n", encoding="utf-8")
    run_git(tree, "add", "notes.txt")
    before = read_bytes(tree)

    done = run_pull(workspace, tree)

    assert done.returncode == 1, done.stdout + done.stderr
    assert done.stdout == (
        "canon pull: the index holds staged changes; a pull is a commit of its own\n"
    )
    assert read_bytes(tree) == before
    assert run_git(tree, "status", "--porcelain", "--untracked-files=all") == "A  notes.txt"


def test_an_uncommitted_card_is_refused_and_changes_nothing(tmp_path: Path) -> None:
    """A3 step 3: the cards' folder is read from one commit too, so a card changed and not
    committed in the research workspace refuses the pull, exit 1."""
    workspace, tree = make_fixture(tmp_path)
    card = workspace / CARDS_IN_WORKSPACE / "mc.sandbox-lab.md"
    card.write_bytes(card.read_bytes() + b"\nA line not committed.\n")
    before = read_bytes(tree)

    done = run_pull(workspace, tree)

    assert done.returncode == 1, done.stdout + done.stderr
    assert done.stdout == (
        f"canon pull: {CARDS_IN_WORKSPACE}/mc.sandbox-lab.md: uncommitted change in the research"
        " workspace; commit it or run the pull from a clean tree\n"
    )
    assert read_bytes(tree) == before
    assert run_git(tree, "status", "--porcelain", "--untracked-files=all") == ""


def test_a_generator_refusal_restores_canon_and_the_derived_files(tmp_path: Path) -> None:
    """A3 step 6: a refusal of A5 after the new canon/ is in place puts canon/ back and writes no
    derived file; the pull exits 1 with A5's line and nothing else."""
    workspace, tree = make_fixture(tmp_path)
    first = run_pull(workspace, tree)
    assert first.returncode == 0, first.stdout + first.stderr
    run_git(tree, "commit", "--quiet", "--message", "canon: the first pull\n\nRefs: none")
    # A new commit of the workspace, so that the next pull copies the canon again; and a
    # machines.toml, changed and not staged, that names a machine the fixture canon lacks.
    events = workspace / CANON_IN_WORKSPACE / "events.yaml"
    events.write_bytes(events.read_bytes() + b"- {name: run.finished}\n")
    run_git(workspace, "commit", "--quiet", "--all", "--message", "an event more")
    (tree / MACHINES_TOML).write_bytes(MACHINES_LACKING_ONE.encode("utf-8"))
    before = read_bytes(tree)
    assert any(path.startswith("canon/") for path in before)

    done = run_pull(workspace, tree)

    assert done.returncode == 1, done.stdout + done.stderr
    assert done.stdout == (
        f'machines: {MACHINES_TOML}:8: no machine "lamp" in canon/state-machines.yaml\n'
    )
    assert read_bytes(tree) == before
    assert run_git(tree, "diff", "--cached", "--name-only") == ""
    assert run_git(tree, "status", "--porcelain", "--untracked-files=all") == f"M {MACHINES_TOML}"
