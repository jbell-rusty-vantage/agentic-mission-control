"""`./dev canon adopt` and `./dev canon owed`: the local canon addendum, `canon-local.toml` (John,
2026-12-10, startup mode; docs/CHECKS.md).

    ./dev canon adopt [--why TEXT] [--dry-run] [--root P]
    ./dev canon owed [--root P]

`adopt` records in `canon-local.toml` each name `canon.name` fails that the canon holds in no
spelling: a table, function, read, member, event type, operation or refusal code, and a field with
its object (the object made known where the canon lacks it). A name the canon writes another way is
never adopted: it stays a failure, and the code takes the canon's spelling. It prints each name it
adopted, writes nothing with `--dry-run`, and exits 0; run twice, it adds nothing.

`owed` prints the entries by class: what a later canon change carries into the specifications
repository, after which `./dev canon pull` drops each one the canon holds. It exits 0.

Both exit 2 when a file they read is missing or does not parse. They run in the repository's
environment (the canon is YAML) and read the waiting list with the Canon enforcer's own reader, so
they see exactly the names the rule sees.
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY / "tools" / "canon"))
sys.path.append(str(REPOSITORY / "tools" / "quality"))  # after the standard library: _launch.py

from canon import read_waiting  # noqa: E402 (the Canon enforcer, tools/quality/canon.py)
from names import (  # noqa: E402 (tools/canon is not a package)
    CLASSES,
    LOCAL,
    CanonUnreadable,
    LocalName,
    check_names,
    declared_names,
    find_unheld,
    load_canon,
    load_local,
    merge_local,
    render_local,
)


def adopt(root: Path, why: str, today: str, dry_run: bool) -> list[str]:
    """Record in the root's `canon-local.toml` each declared name the canon and the addendum hold
    in no spelling, and return the lines to print: one for each name, then what still fails."""
    local = load_local(root)
    canon = merge_local(load_canon(root / "canon"), local)
    declared = declared_names(root, read_waiting(root))
    unheld = find_unheld(canon, declared)
    adopted = [
        LocalName(d.name_class, d.name, d.owner if d.name_class == "field" else None, why, today)
        for d in unheld
    ]
    verb = "would adopt" if dry_run else "adopted"
    lines = []
    for entry, d in zip(adopted, unheld, strict=True):
        where = d.path if d.line is None else f"{d.path}:{d.line}"
        lines.append(f"canon adopt: {verb} {entry.shown()} ({where})")
    if adopted and not dry_run:
        (root / LOCAL).write_bytes(render_local([*local, *adopted]).encode("utf-8"))
    if not adopted:
        lines.append(f"canon adopt: nothing to adopt; {LOCAL} is unchanged")
    remaining = check_names(merge_local(canon, adopted), declared)
    if remaining:
        lines.append(
            f"canon adopt: {len(remaining)} line(s) of canon.name remain, each a name the canon "
            "writes another way: ./dev check canon, then take the canon's spelling"
        )
    return lines


def owed(root: Path) -> list[str]:
    """The entries of the root's `canon-local.toml`, by class, with when and why each was added."""
    entries = load_local(root)
    if not entries:
        return [f"canon owed: {LOCAL} holds no name; nothing is owed to the canon"]
    lines = [
        f"canon owed: {len(entries)} name(s) of {LOCAL} for a canon change in the specifications "
        "repository; ./dev canon pull then drops each one the canon holds"
    ]
    for name_class in CLASSES:
        group = [entry for entry in entries if entry.name_class == name_class]
        if group:
            lines.append(f"{name_class} ({len(group)})")
        for entry in group:
            subject = entry.name if entry.owner is None else f"{entry.name} of {entry.owner}"
            lines.append(f"  {subject}  [{entry.added}] {entry.why}")
    return lines


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="./dev canon",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="adopt|owed")
    p_adopt = commands.add_parser("adopt", help="record the new names in canon-local.toml")
    p_adopt.add_argument("--why", help="why the names are added (default: the command and date)")
    p_adopt.add_argument("--dry-run", action="store_true", help="print what it would adopt only")
    p_owed = commands.add_parser("owed", help="the names to carry into a canon change")
    for sub in (p_adopt, p_owed):
        sub.add_argument("--root", type=Path, default=REPOSITORY, help="the repository")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    root = args.root.resolve()
    today = datetime.now(UTC).astimezone().date().isoformat()
    try:
        if args.command == "adopt":
            why = args.why or f"adopted by ./dev canon adopt on {today}"
            lines = adopt(root, why, today, args.dry_run)
        else:
            lines = owed(root)
    except CanonUnreadable as error:
        print(error, file=sys.stderr)
        return 2
    except OSError as error:
        print(f"canon {args.command}: could not run: {error}", file=sys.stderr)
        return 2
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
