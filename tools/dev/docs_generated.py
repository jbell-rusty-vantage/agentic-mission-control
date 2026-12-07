"""The generated files of `./dev docs` that need the repository's environment (02, 7.4; 00, A3
step 6; 01, 7.4 `skill_entries`): run as `python docs_generated.py --root <tree> [--check]`.

- From the files of `canon/` (00's three generators, through `tools/canon/pull.derive`):
  `src/mission_control/domain/surface/feature_keys.py`, `tools/quality/retired-names.toml` and the
  tables of `tests/tables/machines/`. Read only where the tree has `canon/`.
- From the registry (01's `skill_entries` of the snapshot the API process serves):
  `skills/mission-control/entries.json`, one entry for each `missionctl` command. Only where the
  tree holds `src/mission_control/`: 00's fixture tree holds `canon/` alone.
- The feature maps, `features/<map>.md`, from `features/<map>.toml`, the registry's snapshot,
  `.sdlc/modules.json` and the contract package's SQL (`tools/dev/feature_maps.py`; MCB-16). Only
  where the tree holds `src/mission_control/`.

- The index of `./dev search` (7.4: `./dev docs` "rebuilds its index"),
  `.generated/search-index.json`, through `tools/search/search.py`'s `write_index`: in every tree,
  00's fixture tree among them. It is untracked and not one of `generated`'s paths, so
  `shells.generated`, which judges committed files, never reads it; it is written again each run.

With `--check` it writes nothing, prints the path of each committed file that differs, one a line,
and exits 1 when one does, else 0; `shells.generated` (7.3) reads those paths and writes its
lines. Without it, it writes what differs and prints each path on stderr, then the index. Exit 2
when it could not run.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENTRIES = "skills/mission-control/entries.json"
sys.path.insert(0, str(ROOT / "tools" / "canon"))
sys.path.insert(0, str(ROOT / "tools" / "search"))

import pull  # noqa: E402 (tools/canon is not a package)
import search  # noqa: E402 (nor is tools/search)
from coordinator_skill import artifacts as coordinator_references  # noqa: E402
from dev_docs import holds_code  # noqa: E402
from feature_maps import FeatureMapError, render_maps  # noqa: E402
from names import CanonUnreadable  # noqa: E402
from registry_snapshot import make_snapshot, render_snapshot  # noqa: E402

from mission_control.domain.surface.surface_generator import skill_entries  # noqa: E402


def entries_text() -> str:
    """The skill's entries, as `./dev docs` writes them: a JSON object with one list, `entries`."""
    listed = [
        {"name": entry.name, "summary": entry.summary, "command_line": entry.command_line}
        for entry in skill_entries(make_snapshot())
    ]
    return json.dumps({"entries": listed}, indent=2, ensure_ascii=False) + "\n"


def generated(root: Path) -> dict[str, str | None]:
    """Every generated path of the tree and the text its sources give (None: the path goes)."""
    found: dict[str, str | None] = {}
    if (root / "canon").is_dir():
        derived, _notes = pull.derive(root)
        found.update(derived)
    if holds_code(root):  # 00's fixture tree holds canon/ alone
        found[ENTRIES] = entries_text()
        if (root / "skills/mission-control-coordinator/SKILL.md").is_file():
            for name, contents in coordinator_references(make_snapshot()).items():
                found[f"skills/mission-control-coordinator/references/{name}"] = contents
        found.update(render_maps(root, json.loads(render_snapshot())["entries"]))
    return found


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="docs_generated.py")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    try:
        everything = generated(root)
    except (OSError, ValueError, KeyError, FeatureMapError) as error:
        print(f"docs: the generated files could not be made: {error}", file=sys.stderr)
        return 2
    if args.check:
        # A file the tree does not hold is not judged here: `shells.generated` reads committed ones.
        present = {path: text for path, text in everything.items() if (root / path).exists()}
        stale = pull.find_stale(root, present)
        for path in sorted(stale):
            print(path)  # `shells.generated` writes the rule's line (tools/quality/shells.py)
        return 1 if stale else 0
    stale = pull.find_stale(root, everything)
    pull.write_derived(root, stale)
    for path in sorted(stale):
        print(f"dev: wrote {path}", file=sys.stderr)
    return write_search_index(root)


def write_search_index(root: Path) -> int:
    """The index of `./dev search`, written last: every file it reads is written by then."""
    try:
        index = search.write_index(root)
    except (CanonUnreadable, OSError) as error:
        print(f"docs: the index of ./dev search was not written: {error}", file=sys.stderr)
        return 2
    print(f"dev: wrote {index.relative_to(root).as_posix()}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
