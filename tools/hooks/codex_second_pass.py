"""Apply the Codex reviewer's document corrections against their original context."""

from __future__ import annotations

import difflib
import json
import re
import subprocess
import sys
from pathlib import Path

import commit_owed


def documents(repo: Path, owed: dict) -> dict[str, str]:
    wanted = {row["guide"] for row in owed.get("module_guides", [])}
    for field in ("stale_references", "changed_references"):
        wanted.update(row["document"] for row in owed.get(field, []))
    found = {}
    for name in sorted(wanted.intersection(commit_owed.living_documents(repo))):
        path = repo / name
        if not (
            name.startswith("docs/")
            or path.name == "AGENTS.md"
            or name in {"README.md", "GLOSSARY.md"}
        ):
            continue
        if path.is_file() and path.resolve() == path:
            found[name] = path.read_text(encoding="utf-8")
    return found


def instructions(repo: Path, owed: dict, originals: dict[str, str]) -> str:
    patch = commit_owed.git(repo, "show", "--no-ext-diff", "--format=short", owed["commit"])
    excerpts = {name: text[:12000] for name, text in originals.items()}
    return (
        "\nFor Codex, the hook performs writes. Return each proposed edit as a unique, exact "
        "before/after text replacement in an existing document. In report, use the four "
        "headings above. The hook applies your edits and handles requested regeneration. "
        "Use the committed diff and current document text below, and read further when needed.\n"
        + patch[:48000]
        + "\nCurrent document excerpts:\n"
        + json.dumps(excerpts)
    )


def apply_edits(repo: Path, originals: dict[str, str], edits: list[dict]) -> list[str]:
    revised = originals.copy()
    for edit in edits:
        name, before, after = edit["path"], edit["before"], edit["after"]
        if name not in revised or not before or revised[name].count(before) != 1:
            raise ValueError(f"edit did not match one passage in an eligible document: {name}")
        revised[name] = revised[name].replace(before, after, 1)

    patches = []
    changed = []
    for name, old in originals.items():
        new = revised[name]
        if old == new:
            continue
        path = repo / name
        if path.name == "AGENTS.md":
            blocks = r"^<!-- BEGIN:.*?^<!-- END:[^\n]*"
            if len(new.splitlines()) > len(old.splitlines()) or re.findall(
                blocks, old, re.MULTILINE | re.DOTALL
            ) != re.findall(blocks, new, re.MULTILINE | re.DOTALL):
                raise ValueError(f"edit grows the guide or changes its generated block: {name}")
        if path.resolve() != path or path.read_text(encoding="utf-8") != old:
            raise ValueError(f"document changed during review: {name}")
        for line in difflib.unified_diff(
            old.splitlines(True), new.splitlines(True), f"a/{name}", f"b/{name}"
        ):
            patches.append(
                line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
            )
        changed.append(name)
    if patches:
        done = subprocess.run(
            ["git", "apply", "--whitespace=nowarn", "-"],
            cwd=repo,
            input="".join(patches).encode(),
            capture_output=True,
            check=False,
        )
        if done.returncode:
            raise ValueError(done.stderr.decode(errors="replace").strip())
    return changed


def regenerate(repo: Path, commands: list[str]) -> None:
    if not commands:
        return
    if commands != ["./dev docs"]:
        raise ValueError(f"unrecognized document generator: {commands}")
    # The full build command also generates code, tests, and the registry snapshot.
    # Run its two document writers for this documentation-only pass.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dev"))
    from dev_docs import write_code_map, write_guide

    write_guide(repo)
    write_code_map(repo)
