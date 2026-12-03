"""The first pass after a commit, with no model: what does this commit leave owed?

Run by Git's `post-commit` hook for every commit, by any tool or person, and by the second
pass as a fallback where the Git hook is not installed. It reads the commit, and writes one
small JSON file into the owed queue when the commit leaves a document or a test owed. For a
commit of documents, generated files, formatting or waiting paths it writes nothing: that is
the noise filter (owner decisions FV-D183, FV-D186).

Standard library only, so it runs before `uv sync`. It never fails a commit: every error is
swallowed and the exit status is 0.

    python tools/hooks/commit_owed.py                 # classify HEAD, write the owed file
    python tools/hooks/commit_owed.py --commit <sha>  # classify another commit
    python tools/hooks/commit_owed.py --print         # print the result, write nothing
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

# A modified file's change must be at least this many lines, whitespace aside, before a
# document that names it is worth a second look.
MIN_CHANGED_LINES = 20
# Never hand the second pass more than this many of any one kind: past it the commit is a
# sweep, and a sweep is the building session's to document.
MAX_ITEMS_PER_KIND = 25

CODE_ROOTS = (
    "src/",
    "packages/",
    "tools/",
    "scripts/",
    "deployments/",
    "integrations/",
    "agent_server/",
    "infra/",
)
CODE_ROOT_FILES = {"dev", "dev.ps1", "Makefile", "pyproject.toml"}
GENERATED = (
    "uv.lock",
    "skills-lock.json",
    "docs/CODE-MAP.md",
    "skills/mission-control/entries.json",
    ".agents/skills/",
    ".claude/skills/",
    "canon/",
    "releases/",
    "evidence/",
    "src/mission_control/shipped/",
    "src/mission_control/adapters/postgres/wrappers/",
)
GENERATED_PARTS = ("/generated/", "/.generated/", "/__pycache__/")
# Documents that describe how the code is today. Dated specifications, decision records and
# research are provenance: a path they name was true when they were written.
DOC_SKIP = (
    "docs/specs/",
    "docs/adr/",
    "docs/research/",
    "docs/qualification/",
    "internal_hidden_docs/",
    "experiments/",
    ".agents/",
    ".claude/",
    ".cursor/",
    "tests/",
)
SKIP_TRAILER = re.compile(r"^Second-pass:\s*skip\b", re.IGNORECASE | re.MULTILINE)
REFS_TRAILER = re.compile(r"^Refs:\s*(.+)$", re.MULTILINE)


@dataclass(frozen=True)
class Change:
    status: str  # A, M, D or R
    path: str
    old_path: str | None = None
    lines: int = 0  # lines added and deleted, whitespace aside


@dataclass
class Owed:
    commit: str
    subject: str
    refs: list[str]
    repository: str
    created: str
    state: str = "pending"
    stale_references: list[dict] = field(default_factory=list)
    changed_references: list[dict] = field(default_factory=list)
    module_guides: list[dict] = field(default_factory=list)
    regenerate: list[str] = field(default_factory=list)
    tests: dict = field(default_factory=dict)

    def empty(self) -> bool:
        return not (
            self.stale_references
            or self.changed_references
            or self.module_guides
            or self.regenerate
            or self.tests
        )


def git(repo: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return out.stdout if out.returncode == 0 else ""


def kind_of(path: str) -> str:
    """One of `generated`, `test`, `document`, `code`, `other`."""
    wrapped = f"/{path}"
    if path in GENERATED or any(path.startswith(p) for p in GENERATED if p.endswith("/")):
        return "generated"
    if any(part in wrapped for part in GENERATED_PARTS):
        return "generated"
    if path.startswith("tests/") or "/tests/" in wrapped:
        return "test"
    if path.endswith(".md"):
        return "document"
    if path in CODE_ROOT_FILES or path.startswith(CODE_ROOTS):
        return "code"
    return "other"


def read_changes(repo: Path, commit: str) -> list[Change]:
    """The commit's files against its first parent, renames followed, whitespace ignored."""
    lines: dict[str, int] = {}
    for row in git(repo, "show", "--format=", "--numstat", "-M", "-w", commit).splitlines():
        parts = row.split("\t")
        if len(parts) != 3:
            continue
        added, deleted, name = parts
        if "=>" in name:  # a rename: `old => new` or `dir/{old => new}/file`
            name = re.sub(r"\{[^{}]* => ([^{}]*)\}", r"\1", name)
            name = name.split(" => ")[-1].replace("//", "/")
        count = (int(added) if added.isdigit() else 0) + (int(deleted) if deleted.isdigit() else 0)
        lines[name] = count
    changes: list[Change] = []
    for row in git(repo, "show", "--format=", "--name-status", "-M", commit).splitlines():
        parts = row.split("\t")
        if len(parts) < 2:
            continue
        status = parts[0][0]
        if status == "R" and len(parts) == 3:
            changes.append(Change("R", parts[2], parts[1], lines.get(parts[2], 0)))
        elif status in "AMD":
            changes.append(Change(status, parts[1], None, lines.get(parts[1], 0)))
    return changes


def waiting_paths(repo: Path) -> list[str]:
    """Every `path` of `tools/quality/waiting.toml`, where the build has written one, read by the
    Waiting enforcer's own reader (standard library only, as a hook needs). A list it refuses
    raises, so that the first pass writes nothing rather than take every path as off the list."""
    file = repo / "tools" / "quality" / "waiting.toml"
    if not file.is_file():
        return []
    quality = Path(__file__).resolve().parents[2] / "tools" / "quality"  # the hook's own reader
    if str(quality) not in sys.path:
        sys.path.append(str(quality))  # after the standard library (tools/quality/_launch.py)
    waiting = importlib.import_module("waiting")
    entries = waiting.parse_list(file.read_text(encoding="utf-8"), "tools/quality/waiting.toml")
    return [entry.path.rstrip("/") for entry in entries]


def is_waiting(path: str, waiting: list[str]) -> bool:
    return any(path == w or path.startswith(w + "/") for w in waiting)


def living_documents(repo: Path) -> list[str]:
    """The tracked Markdown files that say how the code is today."""
    out = []
    for path in git(repo, "ls-files", "*.md").splitlines():
        if path.startswith(DOC_SKIP) or kind_of(path) == "generated":
            continue
        out.append(path)
    return out


def spellings(path: str) -> list[str]:
    """The ways a document may write a path: whole, and without the package's prefix."""
    forms = [path]
    for prefix in ("src/mission_control/", "src/"):
        rest = path.removeprefix(prefix)
        if rest != path and "/" in rest:
            forms.append(rest)
    return forms


def mentions(repo: Path, paths: list[str], documents: list[str]) -> dict[str, list[dict]]:
    """For each path, the documents and lines that name it."""
    if not paths or not documents:
        return {}
    patterns = sorted({form for path in paths for form in spellings(path)})
    out = subprocess.run(
        ["git", "-C", str(repo), "grep", "-n", "-F", "-I", "-f", "-", "--", *documents],
        input="\n".join(patterns),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    ).stdout
    found: dict[str, list[dict]] = {}
    for row in out.splitlines():
        doc, _, rest = row.partition(":")
        number, _, text = rest.partition(":")
        if not number.isdigit():
            continue
        for path in paths:
            if any(form in text for form in spellings(path)):
                found.setdefault(path, []).append({"document": doc, "line": int(number)})
    return found


def module_guide(repo: Path, path: str) -> str | None:
    """The nearest `AGENTS.md` above a path, the root's aside."""
    for parent in PurePosixPath(path).parents:
        if str(parent) in (".", ""):
            return None
        guide = f"{parent}/AGENTS.md"
        if (repo / guide).is_file():
            return guide
    return None


def classify(repo: Path, commit: str) -> Owed | None:
    """What the commit leaves owed, or None when it leaves nothing."""
    if os.environ.get("DEV_SECOND_PASS", "").lower() == "off":
        return None
    sha = git(repo, "rev-parse", commit).strip()
    if not sha:
        return None
    parents = git(repo, "rev-list", "--parents", "-n", "1", sha).split()
    if len(parents) > 2:  # a merge brings in commits that were each classified already
        return None
    message = git(repo, "show", "-s", "--format=%B", sha)
    if SKIP_TRAILER.search(message):
        return None
    refs_line = REFS_TRAILER.search(message)
    refs = re.findall(r"[A-Z]+-\d+", refs_line.group(1)) if refs_line else []
    owed = Owed(
        commit=sha,
        subject=message.splitlines()[0] if message else "",
        refs=refs,
        repository=str(repo).replace("\\", "/"),
        created=datetime.now(UTC).isoformat(timespec="seconds"),
    )

    waiting = waiting_paths(repo)
    changes = [c for c in read_changes(repo, sha) if not is_waiting(c.path, waiting)]
    code = [c for c in changes if kind_of(c.path) == "code"]
    tests_changed = [c.path for c in changes if kind_of(c.path) == "test"]
    if not code and not any(c.status in "DR" and kind_of(c.path) == "document" for c in changes):
        return None

    documents = living_documents(repo)
    gone = [c for c in changes if c.status in "DR" and kind_of(c.path) in ("code", "document")]
    gone_paths = [c.old_path or c.path for c in gone]
    for change in gone:
        old = change.old_path or change.path
        for hit in mentions(repo, [old], documents).get(old, []):
            if hit["document"] in gone_paths or hit["document"] == change.path:
                continue
            owed.stale_references.append(
                {
                    **hit,
                    "path": old,
                    "now": change.path if change.status == "R" else None,
                    "what": "renamed" if change.status == "R" else "deleted",
                }
            )

    large = [c.path for c in code if c.status == "M" and c.lines >= MIN_CHANGED_LINES]
    by_path = mentions(repo, large, documents)
    for path in large:
        for hit in by_path.get(path, []):
            owed.changed_references.append({**hit, "path": path})

    structural = [c for c in code if c.status in "ADR"]
    guides: dict[str, list[str]] = {}
    for change in structural:
        guide = module_guide(repo, change.path)
        if guide:
            guides.setdefault(guide, []).append(f"{change.status} {change.path}")
    owed.module_guides = [{"guide": g, "changes": c[:12]} for g, c in sorted(guides.items())]
    # A home gained, moved or lost changes the code map, which `./dev docs` writes from
    # `.sdlc/modules.json` (02, 5.2 and 7.4).
    mapped = [c for c in structural if c.path.startswith(("src/", "packages/"))]
    if mapped and (repo / ".sdlc" / "modules.json").is_file():
        owed.regenerate = ["./dev docs"]

    product = [c for c in code if c.path.startswith(("src/", "packages/"))]
    weight = sum(c.lines for c in product if c.status != "D")
    if not tests_changed and (weight >= MIN_CHANGED_LINES or any(c.status == "A" for c in product)):
        owed.tests = {
            "why": "code changed and no file under tests/ changed beside it",
            "code": [c.path for c in product if c.status != "D"][:MAX_ITEMS_PER_KIND],
        }

    owed.stale_references = owed.stale_references[:MAX_ITEMS_PER_KIND]
    owed.changed_references = owed.changed_references[:MAX_ITEMS_PER_KIND]
    return None if owed.empty() else owed


class LedgerError(Exception):
    """`DEV_LEDGER_DIR` is set and names no folder; the message names the fix."""


def find_ledger(repo: Path) -> Path | None:
    """The ledger: `DEV_LEDGER_DIR` when it is set, else the first `.ledger` folder of the
    repository or a folder above it; None when there is none. A `DEV_LEDGER_DIR` that names no
    folder raises LedgerError rather than fall back to another ledger. The one finder of the
    ledger: the stack's claim (`tools/dev/stack.py`) is found by it too."""
    named = os.environ.get("DEV_LEDGER_DIR")
    if named:
        if not Path(named).is_dir():
            raise LedgerError(
                f"DEV_LEDGER_DIR is {named}, which names no folder: create that folder, or"
                " unset DEV_LEDGER_DIR to use the .ledger folder above the repository"
            )
        return Path(named)
    for parent in [repo, *repo.parents]:
        if (parent / ".ledger").is_dir():
            return parent / ".ledger"
    return None


def queue_dir(repo: Path) -> Path:
    """The owed queue: in the ledger where there is one, else inside `.git`, never committed."""
    ledger = find_ledger(repo)
    if ledger is not None:
        return ledger / "owed" / repo.name
    git_dir = git(repo, "rev-parse", "--absolute-git-dir").strip()
    return Path(git_dir or repo / ".git") / "owed"


def owed_file(repo: Path, sha: str) -> Path:
    return queue_dir(repo) / f"{sha[:12]}.json"


def write_owed(repo: Path, owed: Owed, *, dispatch: dict | None = None) -> Path:
    target = owed_file(repo, owed.commit)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():  # classified already, by the Git hook or by the fallback
        return target
    partial = target.with_suffix(".json.partial")
    data = asdict(owed)
    if dispatch:
        data["dispatch"] = dispatch
    partial.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")
    partial.replace(target)
    return target


def repo_root(start: Path) -> Path | None:
    top = subprocess.run(
        ["git", "-C", str(start), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    return Path(top) if top else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--commit", default="HEAD")
    parser.add_argument("--post-commit", action="store_true", help="dispatch the harness reviewer")
    parser.add_argument("--print", action="store_true", dest="show")
    args = parser.parse_args(argv)
    try:
        repo = repo_root(Path.cwd())
        if repo is None:
            return 0
        owed = classify(repo, args.commit)
        if owed is None:
            if args.show:
                sys.stdout.write("nothing owed\n")
            return 0
        if args.show:
            sys.stdout.write(json.dumps(asdict(owed), indent=2) + "\n")
            return 0
        backend = os.environ.get("DEV_SECOND_PASS_BACKEND")
        session = os.environ.get("CODEX_THREAD_ID")
        dispatch = None
        if backend and backend not in ("codex", "claude"):
            sys.stderr.write(f"commit_owed: unknown DEV_SECOND_PASS_BACKEND: {backend}\n")
            backend = None
            session = None
        if args.post_commit and session and not os.environ.get("CLAUDECODE"):
            dispatch = {"session": session, "backend": backend or "codex"}
        target = write_owed(repo, owed, dispatch=dispatch)
        count = (
            len(owed.stale_references)
            + len(owed.changed_references)
            + len(owed.module_guides)
            + len(owed.regenerate)
            + (1 if owed.tests else 0)
        )
        sys.stdout.write(f"owed after {owed.commit[:12]}: {count} item(s), written to {target}\n")
        if (
            args.post_commit
            and backend
            and not (
                dispatch or os.environ.get("CLAUDECODE") or os.environ.get("DEV_SECOND_PASS_CHILD")
            )
        ):
            import second_pass

            second_pass.start_runner(repo, backend, owed.commit)
    except Exception as error:  # a hook must never fail a commit
        sys.stderr.write(f"commit_owed: {type(error).__name__}: {error}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
