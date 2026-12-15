"""A pull, `./dev canon pull` (specification 00, A3; 9.1; 12.2).

    ./dev canon pull [--root <repository>]

The one way the canon reaches a repository. It reads `DEV_CANON_DIR`, the folder
`platform/mission-control/interviews/sessions/FV-S1/synthesis/canon` in the design checkout. From
one commit of it, it copies the ten canon files into `canon/` byte for byte, makes
`canon/cards.yaml` from the cards of `shared/interviews/features/mc/` and `canon/retired.yaml` from
section 4 of the naming conventions, writes `canon/SOURCE.toml`, then writes again what is
derived from `canon/` alone (the machine tables, `feature_keys.py`, `retired-names.toml`), stages
exactly what it wrote and prints the commit message. It refuses a staged index, an uncommitted
change in the workspace, a missing file, a card that breaks 00's 5.5 and a row of section 4 that
is not three cells; on a refusal `canon/` and the derived files are left as they were, and on any
failure of a generator `canon/` is put back before the failure is raised. After a pull that wrote
`canon/`, it drops from `canon-local.toml`, the local addendum (docs/CHECKS.md), each entry the new
canon holds, writes the file and stages it with the rest, and prints a line for each entry dropped.
Exit 0 pulled or nothing to pull, 1 refused, 2 could not run (no Git or a failed one, a file that
does not parse, is not UTF-8 or cannot be read or written; `.canon-pull/` is removed).
"""

from __future__ import annotations

import argparse
import itertools
import os
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import cards
import machines
import retired
from names import (
    COPIED,
    FAMILY_FILES,
    FILES,
    LOCAL,
    CanonUnreadable,
    LocalName,
    Refusal,
    code_spelling,
    find_canon_spelling,
    join_lines,
    load_canon,
    load_local,
    read_yaml,
    render_local,
    take_list,
    toml_string,
)
from source import RECORD, check_source, hash_file

REPOSITORY = Path(__file__).resolve().parents[2]
# The two other places of the research workspace a pull reads (A3): the cards, and the naming
# conventions, whose section 4 gives canon/retired.yaml.
CARDS = "interviews/features/mc"
NAMING = "interviews/sessions/FV-S1/synthesis/NAMING.md"
STAGING = ".canon-pull"  # the new folder beside canon/ (00, 9.5: the next pull removes a leftover)
KEPT = ".canon-before-pull"  # canon/ as it was, until the derived files are written
SOURCE_HEAD = "# canon/SOURCE.toml: written by ./dev canon pull. Never edited by hand.\n"


class PullError(Exception):
    """Exit 2: the pull could not run. Its message is the line printed on stderr."""


@dataclass(frozen=True)
class Pulled:
    """What a pull did (00, 7.1). Nothing to pull is a Pulled with nothing written."""

    commit: str
    written: tuple[str, ...]  # every path the pull wrote, for the one commit
    message: str  # the commit message the session uses; "" when nothing was written
    lines: tuple[str, ...]  # what the pull prints: its notes, the paths, the message


def run_git(where: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Git in `where`. Raises PullError (exit 2) where there is no Git to run."""
    try:
        return subprocess.run(
            ["git", "-C", str(where), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
        )  # fmt: skip
    except FileNotFoundError as error:
        raise PullError("canon pull: git: not found; install Git or put it on PATH") from error


def read_canon_dir() -> Path:
    """A3 step 1: the setting DEV_CANON_DIR, which must be set."""
    setting = os.environ.get("DEV_CANON_DIR")
    if not setting:
        raise PullError("canon pull: DEV_CANON_DIR: not set")
    return Path(setting)


def find_workspace(canon_dir: Path) -> Path:
    """A3 step 1: the research workspace that holds DEV_CANON_DIR."""
    if not canon_dir.is_dir():
        raise PullError(f"canon pull: DEV_CANON_DIR: {canon_dir} is not a folder")
    top = run_git(canon_dir, "rev-parse", "--show-toplevel")
    if top.returncode != 0:
        raise PullError(f"canon pull: DEV_CANON_DIR: {canon_dir} is not inside a Git working tree")
    return Path(top.stdout.strip())


def refuse_staged_index(root: Path) -> None:
    """A3 step 2: a pull is a commit of its own."""
    if run_git(root, "rev-parse", "--show-toplevel").returncode != 0:
        raise PullError(f"canon pull: {root} is not a Git working tree")
    if run_git(root, "diff", "--cached", "--quiet").returncode != 0:
        raise Refusal(["canon pull: the index holds staged changes; a pull is a commit of its own"])


def input_paths(canon_rel: str) -> tuple[str, str]:
    """Select one layout from the requested canon. Never mix old and new sources."""
    if canon_rel.startswith("platform/mission-control/"):
        return f"shared/{CARDS}", f"platform/mission-control/{NAMING}"
    return CARDS, NAMING


def refuse_uncommitted(workspace: Path, canon_rel: str) -> None:
    """A3 step 3: the files copied are the files of one commit."""
    done = run_git(workspace, "status", "--porcelain", "--untracked-files=all", "--",
                   canon_rel, *input_paths(canon_rel))  # fmt: skip
    if done.returncode != 0:
        what = join_lines(done.stderr)
        raise PullError(f"canon pull: git status failed in the research workspace: {what}")
    changed = [entry[3:].strip('"') for entry in done.stdout.splitlines() if entry.strip()]
    if changed:
        raise Refusal(
            [
                f"canon pull: {path}: uncommitted change in the research workspace; commit it or "
                "run the pull from a clean tree"
                for path in changed
            ]
        )


def read_commit(workspace: Path) -> tuple[str, str]:
    """A3 step 4: the workspace's commit and that commit's committer date. A Git that fails is
    exit 2, so that no record is written without its commit."""
    head = run_git(workspace, "rev-parse", "HEAD")
    if head.returncode != 0:
        what = join_lines(head.stderr)
        raise PullError(f"canon pull: git rev-parse HEAD failed in the research workspace: {what}")
    commit = head.stdout.strip()
    shown = run_git(workspace, "show", "-s", "--format=%cI", commit)
    if shown.returncode != 0:
        what = join_lines(shown.stderr)
        raise PullError(f"canon pull: git show failed in the research workspace: {what}")
    return commit, shown.stdout.strip()


def find_spelling_notes(folder: Path, canon_rel: str) -> list[str]:
    """A3 step 5a: each two entries of one family that have one code spelling, as a note. A file
    that does not parse, or has no list `entries`, raises CanonUnreadable (exit 2)."""
    notes: list[str] = []
    for name in FAMILY_FILES:
        shown = f"{canon_rel}/{name}"
        document = read_yaml(folder / name, shown, "canon pull")
        entries = take_list(document, "entries", shown, "canon pull")
        family = document.get("family", name)
        groups: dict[str, list[str]] = {}
        for entry in entries:
            written = entry.get("name") if isinstance(entry, dict) else None
            if not isinstance(written, str):
                continue
            if family == "contract_fields":
                if not isinstance(entry.get("object"), str):
                    continue
                key = f"{code_spelling(entry['object'])} . {code_spelling(written)}"
                written = f"{entry['object']} . {written}"
            else:
                key = code_spelling(written)
            if written not in groups.setdefault(key, []):
                groups[key].append(written)
        for spelling, names in groups.items():
            for first, second in itertools.combinations(names, 2):
                notes.append(
                    f'canon pull: note: {family}: "{first}" and "{second}" have one code '
                    f"spelling, {spelling}"
                )
    return notes


def read_cards(workspace: Path, cards_rel: str) -> dict[str, str]:
    """Keep the logical card paths in cards.yaml independent of the workspace layout."""
    folder = workspace / cards_rel
    if not any(folder.glob("*.md")):
        raise Refusal([f"canon pull: {cards_rel}: no cards in the research workspace"])
    return {
        f"{CARDS}/{path.name}": path.read_text(encoding="utf-8")
        for path in sorted(folder.glob("*.md"))
    }


def make_folder(
    workspace: Path, canon_dir: Path, canon_rel: str, folder: Path, commit: str, date: str
) -> None:
    """A3 step 5: the twelve files and SOURCE.toml, in a new folder beside canon/."""
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir()
    missing = [name for name in COPIED if not (canon_dir / name).is_file()]
    if missing:
        where = "missing in the research workspace"
        raise Refusal([f"canon pull: {canon_rel}/{name}: {where}" for name in missing])
    for name in COPIED:
        shutil.copyfile(canon_dir / name, folder / name)
    cards_rel, naming_rel = input_paths(canon_rel)
    card_texts = read_cards(workspace, cards_rel)
    broken = cards.check_cards(card_texts)
    if broken:
        raise Refusal(broken)
    write_text(folder / "cards.yaml", cards.make_cards_yaml(card_texts))
    naming = workspace / naming_rel
    if not naming.is_file():
        raise Refusal([f"canon pull: {naming_rel}: missing in the research workspace"])
    write_text(
        folder / "retired.yaml",
        retired.make_retired_yaml(naming.read_text(encoding="utf-8"), naming_rel),
    )
    hashes = {name: hash_file(folder / name) for name in FILES}
    write_text(folder / RECORD, make_record(commit, date, hashes))


def make_record(commit: str, date: str, hashes: dict[str, str]) -> str:
    """The text of `canon/SOURCE.toml` (5.2): its first line, `commit`, `date` and `files`, the
    hash of each file name, by name. Pure."""
    files = "".join(
        f"{toml_string(name)} = {toml_string(hashes[name])}\n" for name in sorted(hashes)
    )
    return (
        f"{SOURCE_HEAD}commit = {toml_string(commit)}\ndate = {toml_string(date)}\n\n"
        f"[files]\n{files}"
    )


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def derive(root: Path) -> tuple[dict[str, str | None], list[str]]:
    """A3 step 6: what is derived from canon/, each generator reading canon/ only. None deletes."""
    derived: dict[str, str | None] = {}
    derived.update(machines.write_tables(root))
    derived.update(cards.write_feature_keys(root))
    files, notes = retired.write_retired_names(root)
    derived.update(files)
    return derived, notes


def find_stale(root: Path, derived: dict[str, str | None]) -> dict[str, str | None]:
    """The derived files whose bytes on disk are not what the generators give."""
    stale: dict[str, str | None] = {}
    for path, text in derived.items():
        target = root / path
        if text is None:
            if target.exists():
                stale[path] = None
        elif not target.is_file() or target.read_bytes() != text.encode("utf-8"):
            stale[path] = text
    return stale


def write_derived(root: Path, derived: dict[str, str | None]) -> None:
    for path, text in derived.items():
        if text is None:
            (root / path).unlink(missing_ok=True)
        else:
            write_text(root / path, text)


def read_recorded_commit(root: Path) -> str | None:
    """The commit canon/SOURCE.toml records; None when there is no record, or it does not parse
    or names no commit, so that the pull writes it again (00, 15.1)."""
    try:
        record = tomllib.loads((root / "canon" / RECORD).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return None
    commit = record.get("commit")
    return commit if isinstance(commit, str) else None


def recover_leftovers(root: Path) -> None:
    """9.5: a folder a pull that died left beside canon/ is removed, but canon/ as it was, which
    is put back where a pull died between its two renames."""
    for leftover in (root / STAGING, root / KEPT):
        if leftover.exists() and not (root / "canon").exists() and leftover.name == KEPT:
            leftover.rename(root / "canon")
        elif leftover.exists():
            shutil.rmtree(leftover)


def stage(root: Path, paths: Iterable[str]) -> None:
    """A3 step 7: stage exactly the files written (a deleted one as its deletion)."""
    listed = sorted(set(paths))
    done = run_git(root, "add", "--all", "--", *listed)
    if done.returncode != 0:
        raise PullError(f"canon pull: git add failed: {join_lines(done.stderr)}")


def find_dropped(root: Path, local: list[LocalName]) -> tuple[list[LocalName], list[str]]:
    """The entries of `canon-local.toml` the root's canon/ holds in no spelling, which stay, and
    a line for each entry it holds, which the pull drops: a name the canon writes another way is
    dropped too, so that `canon.name` then asks the code for the canon's spelling."""
    if not local:
        return local, []
    canon = load_canon(root / "canon")
    kept: list[LocalName] = []
    lines: list[str] = []
    for entry in local:
        spelling = find_canon_spelling(canon, entry.name_class, entry.name, entry.owner)
        if spelling is None:
            kept.append(entry)
        elif spelling == entry.name:
            lines.append(f"canon pull: {LOCAL}: dropped {entry.shown()}, which the canon holds")
        else:
            lines.append(
                f"canon pull: {LOCAL}: dropped {entry.shown()}, which the canon writes {spelling}; "
                "the code takes that spelling"
            )
    return kept, lines


def pull(root: Path, canon_dir: Path) -> Pulled:
    """A3. Returns what was pulled and the lines to print. Raises Refusal (exit 1), with the notes
    printed before it among its lines, and PullError or CanonUnreadable (exit 2)."""
    workspace = find_workspace(canon_dir)
    canon_rel = canon_dir.resolve().relative_to(workspace.resolve()).as_posix()
    refuse_staged_index(root)
    refuse_uncommitted(workspace, canon_rel)
    local = load_local(root)  # an addendum that does not parse stops the pull before it writes
    commit, date = read_commit(workspace)
    recover_leftovers(root)
    canon = root / "canon"
    if read_recorded_commit(root) == commit and not check_source(root):
        # canon/ is the commit's, as its record says; only what derives from it may be stale. A
        # canon/ that fails its record is written again from the commit below (00, 15.1).
        derived, notes = derive(root)
        stale = find_stale(root, derived)
        if not stale:
            nothing = f"canon pull: canon/ is at {commit}; nothing to pull"
            return Pulled(commit=commit, written=(), message="", lines=(*notes, nothing))
        write_derived(root, stale)
        stage(root, stale)
        return make_pulled(commit, date, sorted(stale), notes)
    staging = root / STAGING
    try:
        make_folder(workspace, canon_dir, canon_rel, staging, commit, date)
        notes = find_spelling_notes(staging, canon_rel)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    before = root / KEPT
    if canon.exists():
        canon.rename(before)
    staging.rename(canon)
    try:
        derived, derived_notes = derive(root)
        kept, dropped = find_dropped(root, local)
    except BaseException as error:
        # Any failure of a generator, a refusal or not, puts canon/ back as it was first (A3,
        # step 6); nothing derived has been written yet.
        shutil.rmtree(canon)
        if before.exists():
            before.rename(canon)
        if isinstance(error, Refusal):
            raise Refusal([*notes, *error.lines]) from error
        raise
    shutil.rmtree(before, ignore_errors=True)
    stale = find_stale(root, derived)
    write_derived(root, stale)
    written = [f"canon/{name}" for name in (*FILES, RECORD)] + sorted(stale)
    if dropped:
        write_text(root / LOCAL, render_local(kept))
        written.append(LOCAL)
    stage(root, [*written, "canon"])
    return make_pulled(commit, date, written, [*notes, *derived_notes, *dropped])


def make_pulled(commit: str, date: str, written: list[str], notes: list[str]) -> Pulled:
    """A3 step 7: the notes, the paths written, a blank line and the commit message."""
    message = f"canon: pull {commit[:12]} of {date}\n\nRefs:"
    lines = (*notes, *written, "", message)
    return Pulled(commit=commit, written=tuple(written), message=message, lines=lines)


def check_canon(root: Path) -> tuple[int, str]:
    """A3 step 8: `./dev check canon` on the tree the pull wrote, through the enforcers' launcher
    (`tools/quality/_launch.py`, which no folder of the standard library's names shadows)."""
    done = subprocess.run(
        [sys.executable, "-X", "utf8", "-P", str(REPOSITORY / "tools" / "quality" / "_launch.py"),
         "canon", "--root", str(root)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )  # fmt: skip
    return done.returncode, done.stdout + done.stderr


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="./dev canon pull",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--root", type=Path, default=REPOSITORY, help="the repository to pull into")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    root = args.root.resolve()
    try:
        pulled = pull(root, read_canon_dir())
    except (PullError, CanonUnreadable) as error:
        print(error, file=sys.stderr)
        return 2
    except (OSError, UnicodeDecodeError) as error:
        # A file that cannot be read, written or renamed, or that is not UTF-8: could not run.
        print(f"canon pull: could not run: {join_lines(error)}", file=sys.stderr)
        return 2
    except Refusal as refusal:
        print("\n".join(refusal.lines))
        return 1
    print("\n".join(pulled.lines))
    if pulled.written:
        code, report = check_canon(root)
        if code != 0:
            print(f"canon pull: ./dev check canon exits {code}; mend this before the commit "
                  f"(00, A3 step 8):\n{report.rstrip()}")  # fmt: skip
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
