"""`./dev docs [--check] [--snapshot] [--root <tree>]`: what the documents are written from (02,
7.4; R-02-53; 00, A3 and A4).

    ./dev docs              write every generated document, then the registry's snapshot
    ./dev docs --check      the `documents` enforcer: exit 1 when the code map is stale
    ./dev docs --snapshot   write `.generated/registry.json` and nothing else (CI's `check` job)

It writes, in the root (the repository unless `--root` names another tree, as 00's walks do):
the directives block of `AGENTS.md` from `directives.toml` (A7, rule 4); `docs/CODE-MAP.md` from
`.sdlc/modules.json`, while neither waits (5.2); from the files of `canon/`, 00's three generators'
files (`feature_keys.py`, `retired-names.toml`, `tests/tables/machines/`); the skill's entries,
`skills/mission-control/entries.json`, from the registry (01's `skill_entries`); the index of
`./dev search`, `.generated/search-index.json` (7.4: it "rebuilds its index"; 02's build questions,
entry 49), in every tree, 00's fixture tree among them; and the registry's snapshot,
`.generated/registry.json`. No clone tracks either file of `.generated/`. The search reads its
index only while it is fresh, and else ranks in memory (`tools/search/search.py`). Where
`DEV_SPECS_DIR` is set it runs 00's check of the provenance page, `./dev why --page
docs/provenance.md`, and fails while an id the page names does not resolve.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from toolchain import UV_MISSING, run_in_environment

ROOT = Path(__file__).resolve().parents[2]
ENFORCERS = ROOT / "tools" / "quality"
TOOLS = ROOT / "tools" / "dev"
SNAPSHOT = Path(".generated") / "registry.json"
WHY = ROOT / "tools" / "canon" / "why.py"
PROVENANCE = "docs/provenance.md"

sys.path.append(str(ENFORCERS))  # after the standard library: see tools/quality/_launch.py
from _enforcer import Context, EnforcerError, enforcer_command  # noqa: E402
from _tree import Tree  # noqa: E402
from directives import BEGIN, END, TABLE, check_keys, parse_rows, render_guide  # noqa: E402
from documents import CODE_MAP, MODULES, read_modules, render_code_map  # noqa: E402


def in_environment(script: Path, *args: str) -> int:
    """A script of `tools/dev/` through `toolchain.run_in_environment`; 2, said, without uv."""
    done = run_in_environment(str(script), *args)
    if done is None:
        print(f"dev: {UV_MISSING}", file=sys.stderr)
        return 2
    return done


def write_snapshot(root: Path) -> int:
    if in_environment(TOOLS / "registry_snapshot.py", str(root / SNAPSHOT)) != 0:
        print("dev: the registry's snapshot was not written", file=sys.stderr)
        return 2
    print(f"dev: wrote {SNAPSHOT.as_posix()}", file=sys.stderr)
    return 0


def holds_code(root: Path) -> bool:
    """The tree holds the code the registry is composed from; 00's fixture tree, which holds
    `canon/` and no other source of `./dev docs` (00's build questions, entry 15), does not."""
    return (root / "src" / "mission_control").is_dir()


def write_guide(root: Path) -> bool:
    """The directives block, from `directives.toml`; False, writing nothing, where it is absent."""
    if not (root / TABLE).is_file():
        return False
    rows, refused = check_keys(parse_rows((root / TABLE).read_text(encoding="utf-8"), TABLE))
    if refused:
        raise EnforcerError(f"{TABLE}: " + "; ".join(v.message for v in refused))
    guide = root / "AGENTS.md"
    lines = guide.read_text(encoding="utf-8").splitlines()
    if BEGIN not in lines or END not in lines or lines.index(BEGIN) > lines.index(END):
        raise EnforcerError(f"AGENTS.md has no block between {BEGIN} and {END}")
    start, end = lines.index(BEGIN), lines.index(END)
    lines[start + 1 : end] = render_guide(rows)
    guide.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return True


def write_code_map(root: Path) -> bool:
    """The code map, from `.sdlc/modules.json`; False, writing nothing, while either waits."""
    tree = Tree(Context(root=root, base=None, step=None))
    if not all(tree.is_read(path) for path in (MODULES, CODE_MAP)) or not tree.exists(MODULES):
        return False
    text = render_code_map(read_modules(tree.read_text(MODULES)))
    (root / CODE_MAP).write_text(text, encoding="utf-8", newline="\n")
    return True


def check_provenance_page(root: Path) -> int:
    """00's A4: `./dev why --page docs/provenance.md`, where `DEV_SPECS_DIR` is set."""
    if not os.environ.get("DEV_SPECS_DIR") or not (root / PROVENANCE).is_file():
        return 0
    done = subprocess.run(
        [sys.executable, "-X", "utf8", str(WHY), "--page", str(root / PROVENANCE)],
        cwd=root,
        check=False,
    )
    return 0 if done.returncode == 0 else 1


def docs(check: bool, snapshot_only: bool, root: Path = ROOT) -> int:
    if check:
        command = enforcer_command("documents", "--root", str(root))
        return subprocess.run(command, check=False).returncode
    if not snapshot_only:
        written: list[str] = []
        try:
            if write_guide(root):
                written.append("AGENTS.md (the directives block)")
            if write_code_map(root):
                written.append(CODE_MAP)
        except EnforcerError as error:
            print(f"dev: docs: {error}", file=sys.stderr)
            return 2
        if written:
            print(f"dev: wrote {', '.join(written)}", file=sys.stderr)
        if in_environment(TOOLS / "docs_generated.py", "--root", str(root)) != 0:
            print("dev: docs: the generated files were not written", file=sys.stderr)
            return 2
        if check_provenance_page(root) != 0:
            print(f"dev: docs: an id of {PROVENANCE} does not resolve", file=sys.stderr)
            return 1
        if not holds_code(root):
            return 0
    return write_snapshot(root)
