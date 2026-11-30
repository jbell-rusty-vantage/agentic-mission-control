"""A pull, `./dev canon pull` (specification 00, A3; 9.1; 12.2).

    ./dev canon pull [--root <repository>]

The one way the canon reaches a repository. It reads `DEV_CANON_DIR`, the folder
`interviews/sessions/FV-S1/synthesis/canon` of the research workspace, a Git working tree. From
one commit of it, it copies the ten canon files into `canon/` byte for byte, makes
`canon/cards.yaml` from the cards of `interviews/features/mc/` and `canon/retired.yaml` from
section 4 of the naming conventions, writes `canon/SOURCE.toml`, then writes again what is
derived from `canon/` alone (the machine tables, `feature_keys.py`, `retired-names.toml`), stages
exactly what it wrote and prints the commit message. It refuses a staged index, an uncommitted
change in the workspace, a missing file, a card that breaks 00's 5.5 and a row of section 4 that
is not three cells; on a refusal `canon/` and the derived files are left as they were.
Exit 0 pulled or nothing to pull, 1 refused, 2 could not run.
"""

from __future__ import annotations

import argparse
import itertools
import os
import shutil
import subprocess
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import cards
import machines
import retired
import yaml
from names import CanonUnreadable, Refused, code_spelling
from source import COPIED, FILES, RECORD, check_source, file_hash

REPOSITORY = Path(__file__).resolve().parents[2]
CARDS = "interviews/features/mc"
NAMING = "interviews/sessions/FV-S1/synthesis/NAMING.md"
STAGING = ".canon-pull"  # the new folder beside canon/ (00, 9.5: the next pull removes a leftover)
KEPT = ".canon-before-pull"  # canon/ as it was, until the derived files are written
SOURCE_HEAD = "# canon/SOURCE.toml: written by ./dev canon pull. Never edited by hand.\n"


class CannotRun(Exception):
    """Exit 2: the pull could not run."""


@dataclass(frozen=True)
class Pulled:
    commit: str
    written: tuple[str, ...]  # every path the pull wrote, for the one commit
    message: str  # the commit message the session uses


def git(where: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(where), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )  # fmt: skip


def find_workspace(canon_dir: Path | None) -> Path:
    """A3 step 1: the research workspace that holds DEV_CANON_DIR."""
    if canon_dir is None:
        raise CannotRun("canon pull: DEV_CANON_DIR: not set")
    if not canon_dir.is_dir():
        raise CannotRun(f"canon pull: DEV_CANON_DIR: {canon_dir} is not a folder")
    top = git(canon_dir, "rev-parse", "--show-toplevel")
    if top.returncode != 0:
        raise CannotRun(f"canon pull: DEV_CANON_DIR: {canon_dir} is not inside a Git working tree")
    return Path(top.stdout.strip())


def refuse_staged_index(root: Path) -> None:
    """A3 step 2: a pull is a commit of its own."""
    if git(root, "rev-parse", "--show-toplevel").returncode != 0:
        raise CannotRun(f"canon pull: {root} is not a Git working tree")
    if git(root, "diff", "--cached", "--quiet").returncode != 0:
        raise Refused(["canon pull: the index holds staged changes; a pull is a commit of its own"])


def refuse_uncommitted(workspace: Path, canon_dir: Path) -> None:
    """A3 step 3: the files copied are the files of one commit."""
    canon_rel = canon_dir.resolve().relative_to(workspace.resolve()).as_posix()
    done = git(workspace, "status", "--porcelain", "--untracked-files=all", "--",
               canon_rel, CARDS, NAMING)  # fmt: skip
    if done.returncode != 0:
        raise CannotRun(f"canon pull: git status failed in the research workspace: {done.stderr}")
    changed = [entry[3:].strip('"') for entry in done.stdout.splitlines() if entry.strip()]
    if changed:
        raise Refused(
            [
                f"canon pull: {path}: uncommitted change in the research workspace; commit it or "
                "run the pull from a clean tree"
                for path in changed
            ]
        )


def read_commit(workspace: Path) -> tuple[str, str]:
    """A3 step 4: the workspace's commit and that commit's committer date."""
    commit = git(workspace, "rev-parse", "HEAD").stdout.strip()
    date = git(workspace, "show", "-s", "--format=%cI", commit).stdout.strip()
    return commit, date


def spelling_notes(folder: Path) -> list[str]:
    """A3 step 5a: each two entries of one family that have one code spelling, as a note."""
    notes: list[str] = []
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    for name in COPIED:
        if name == "objects.map.yaml":
            continue
        document = yaml.load((folder / name).read_bytes(), Loader=loader)  # noqa: S506 (safe)
        family = document.get("family", name) if isinstance(document, dict) else name
        groups: dict[str, list[str]] = {}
        for entry in document.get("entries") or []:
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


def read_cards(workspace: Path) -> dict[str, str]:
    folder = workspace / CARDS
    return {
        f"{CARDS}/{path.name}": path.read_text(encoding="utf-8")
        for path in sorted(folder.glob("*.md"))
    }


def make_folder(workspace: Path, canon_dir: Path, folder: Path, commit: str, date: str) -> None:
    """A3 step 5: the twelve files and SOURCE.toml, in a new folder beside canon/."""
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir()
    missing = [name for name in COPIED if not (canon_dir / name).is_file()]
    if missing:
        canon_rel = canon_dir.resolve().relative_to(workspace.resolve()).as_posix()
        where = "missing in the research workspace"
        raise Refused([f"canon pull: {canon_rel}/{name}: {where}" for name in missing])
    for name in COPIED:
        shutil.copyfile(canon_dir / name, folder / name)
    card_texts = read_cards(workspace)
    broken = cards.check_cards(card_texts)
    if broken:
        raise Refused(broken)
    write_text(folder / "cards.yaml", cards.make_cards_yaml(card_texts))
    naming = workspace / NAMING
    if not naming.is_file():
        raise Refused([f"canon pull: {NAMING}: missing in the research workspace"])
    write_text(
        folder / "retired.yaml",
        retired.make_retired_yaml(naming.read_text(encoding="utf-8"), NAMING),
    )
    hashes = "".join(f'"{name}" = "{file_hash(folder / name)}"\n' for name in sorted(FILES))
    write_text(
        folder / RECORD, f'{SOURCE_HEAD}commit = "{commit}"\ndate = "{date}"\n\n[files]\n{hashes}'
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


def differs(root: Path, derived: dict[str, str | None]) -> dict[str, str | None]:
    """The derived files whose bytes on disk are not what the generators give."""
    changed: dict[str, str | None] = {}
    for path, text in derived.items():
        target = root / path
        if text is None:
            if target.exists():
                changed[path] = None
        elif not target.is_file() or target.read_bytes() != text.encode("utf-8"):
            changed[path] = text
    return changed


def write_derived(root: Path, derived: dict[str, str | None]) -> None:
    for path, text in derived.items():
        if text is None:
            (root / path).unlink(missing_ok=True)
        else:
            write_text(root / path, text)


def recorded_commit(root: Path) -> str | None:
    record = root / "canon" / RECORD
    if not record.is_file():
        return None
    for text in record.read_text(encoding="utf-8").splitlines():
        if text.startswith("commit = "):
            return text.removeprefix("commit = ").strip().strip('"')
    return None


def stage(root: Path, paths: Iterable[str]) -> None:
    """A3 step 7: stage exactly the files written (a deleted one as its deletion)."""
    listed = sorted(set(paths))
    done = git(root, "add", "--all", "--", *listed)
    if done.returncode != 0:
        raise CannotRun(f"canon pull: git add failed: {done.stderr.strip()}")


def pull(root: Path, canon_dir: Path | None, out: list[str]) -> Pulled | None:
    """A3. Returns what was pulled, or None when there was nothing to pull; `out` gets the lines to
    print. Raises Refused (exit 1) or CannotRun (exit 2)."""
    workspace = find_workspace(canon_dir)
    assert canon_dir is not None
    refuse_staged_index(root)
    refuse_uncommitted(workspace, canon_dir)
    commit, date = read_commit(workspace)
    for leftover in (root / STAGING, root / KEPT):
        if leftover.exists() and not (root / "canon").exists() and leftover.name == KEPT:
            leftover.rename(root / "canon")  # a pull that died between its two renames
        elif leftover.exists():
            shutil.rmtree(leftover)
    canon = root / "canon"
    if recorded_commit(root) == commit and not check_source(root):
        # canon/ is the commit's, as its record says; only what derives from it may be stale. A
        # canon/ that fails its record is written again from the commit below (00, 15.1).
        derived, notes = derive(root)
        stale = differs(root, derived)
        out.extend(notes)
        if not stale:
            out.append(f"canon pull: canon/ is at {commit}; nothing to pull")
            return None
        write_derived(root, stale)
        stage(root, stale)
        return finish(commit, date, sorted(stale), out)
    staging = root / STAGING
    try:
        make_folder(workspace, canon_dir, staging, commit, date)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    out.extend(spelling_notes(staging))
    before = root / KEPT
    if canon.exists():
        canon.rename(before)
    staging.rename(canon)
    try:
        derived, notes = derive(root)
    except (Refused, CanonUnreadable):
        shutil.rmtree(canon)
        if before.exists():
            before.rename(canon)
        raise
    shutil.rmtree(before, ignore_errors=True)
    out.extend(notes)
    changed = differs(root, derived)
    write_derived(root, changed)
    written = [f"canon/{name}" for name in (*FILES, RECORD)] + sorted(changed)
    stage(root, [*written, "canon"])
    return finish(commit, date, written, out)


def finish(commit: str, date: str, written: list[str], out: list[str]) -> Pulled:
    message = f"canon: pull {commit[:12]} of {date}\n\nRefs:"
    out.extend(written)
    out.append("")
    out.append(message)
    return Pulled(commit=commit, written=tuple(written), message=message)


def check_canon(root: Path) -> tuple[int, str]:
    """A3 step 8: `./dev check canon` on the tree the pull wrote."""
    done = subprocess.run(
        [sys.executable, "-X", "utf8", str(REPOSITORY / "tools" / "quality" / "canon.py"),
         "--root", str(root)],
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
    setting = os.environ.get("DEV_CANON_DIR")
    root = args.root.resolve()
    out: list[str] = []
    try:
        pulled = pull(root, Path(setting) if setting else None, out)
    except CannotRun as error:
        print(error, file=sys.stderr)
        return 2
    except CanonUnreadable as error:
        print(error, file=sys.stderr)
        return 2
    except Refused as refusal:
        print("\n".join([*out, *refusal.lines]))
        return 1
    print("\n".join(out))
    if pulled is not None:
        code, report = check_canon(root)
        if code != 0:
            print(f"canon pull: ./dev check canon exits {code}; mend this before the commit "
                  f"(00, A3 step 8):\n{report.rstrip()}")  # fmt: skip
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
