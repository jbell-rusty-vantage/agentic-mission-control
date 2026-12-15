"""The feature maps of `features/` (MCB-16; AS-D63 to AS-D65): `features/<map>.md` from its source.

A map's source, `features/<map>.toml`, names the parts of a feature in the order a user meets them:
each part's words, its operations, its modules, the contract functions it calls and the `./dev`
commands that drive it. Everything else a row shows is generated, so that it cannot drift from
the code:

- from the Operation registry, as `./dev docs` composes it from the code (the snapshot it also
  writes to `.generated/registry.json`, which the features enforcer reads): who may call each
  operation, on which
  surfaces, whether it is person only, its summary, and its `missionctl` form (01, 5.8 and 9.3:
  `missionctl <operation> --<field> V`, the document field given as a path);
- from `.sdlc/modules.json` (the code map's source): each module's home, the first of its paths,
  and its specification, whose acceptance file is `tests/acceptance/test_<key>.py`;
- from the contract package's SQL (`packages/mission-control-db-contract/functions/` and
  `internal/`): the tables each function writes, following the functions it calls.

`render_maps(root, registry)` gives every map's path and text; `./dev docs` writes them through
`tools/dev/docs_generated.py`, and `shells.generated` fails while a committed map differs. A source
that names an operation, a module, a function or a table that does not exist is refused with
`FeatureMapError`, so `./dev docs` cannot write a map of what is gone. Standard library only.
"""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

FEATURES = "features"
MODULES = ".sdlc/modules.json"
CONTRACT = "packages/mission-control-db-contract"
ACCEPTANCE = "tests/acceptance"
WRITES = re.compile(r"\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+(?:mission_control\.)?([a-z_]+)")
CALLS = re.compile(r"\bmission_control\.([a-z_]+)\s*\(")
SHOWN_PATHS = 3  # a section shows a module's first paths; the code map shows them all


class FeatureMapError(Exception):
    """A map's source names what does not exist: `./dev docs` writes nothing and says what."""


# ----------------------------------------------------------------------------- the sources


def read_contract(root: Path) -> dict[str, tuple[set[str], set[str]]]:
    """Each contract routine of `functions/` and `internal/`: the tables it writes, and the
    routines it calls."""
    routines: dict[str, tuple[set[str], set[str]]] = {}
    for folder in ("functions", "internal"):
        for path in sorted((root / CONTRACT / folder).glob("*.sql")):
            text = path.read_text(encoding="utf-8")
            code = "\n".join(line.split("--", 1)[0] for line in text.splitlines())
            routines[path.stem] = (set(WRITES.findall(code)), set(CALLS.findall(code)))
    return routines


def find_tables(routines: Mapping[str, tuple[set[str], set[str]]], name: str) -> set[str]:
    """The tables a routine writes, itself or through the routines it calls."""
    seen: set[str] = set()
    tables: set[str] = set()
    pending = [name]
    while pending:
        current = pending.pop()
        if current in seen or current not in routines:
            continue
        seen.add(current)
        writes, calls = routines[current]
        tables |= writes
        pending.extend(calls)
    return tables


def read_modules(root: Path) -> dict[str, dict[str, Any]]:
    entries = json.loads((root / MODULES).read_text(encoding="utf-8"))
    return {entry["name"]: entry for entry in entries}


# ---------------------------------------------------------------------------- the rendering


def missionctl_form(name: str, entry: Mapping[str, Any], examples: Mapping[str, str]) -> str | None:
    """The operation's `missionctl` line with its required fields, or None off the CLI. A field's
    value is the source's example for it (a stage is a manifest pointer, not a key), else its
    name in capitals."""
    if "cli" not in entry["surfaces"]:
        return None
    document = entry.get("document_field")
    words = ["missionctl", *name.split("_")]
    for field in entry["request_schema"].get("required", []):
        if field != document:
            words.append(f"--{field.replace('_', '-')} {examples.get(field, field.upper())}")
    if document:
        words.append(document.upper())
    return " ".join(words)


def describe_caller(entry: Mapping[str, Any]) -> str:
    who = ", ".join(entry["principals"]) + (" (person only)" if entry["personOnly"] else "")
    where = ", ".join(sorted(entry["surfaces"]))
    local = "; runs in missionctl, no server" if entry.get("local") else ""
    return f"{entry['mode']} · {who} · {where}{local}"


def code(text: str) -> str:
    return f"`{text}`"


def acceptance_file(root: Path, specification: str) -> str:
    path = f"{ACCEPTANCE}/test_{specification.replace('-', '_')}.py"
    if not (root / path).is_file():
        raise FeatureMapError(f"the acceptance file {path} of {specification} does not exist")
    return path


def owning_module(operation: str, modules: Mapping[str, Mapping[str, Any]]) -> str:
    """The module that owns an operation: the one whose paths hold the file of the service its
    domain's `services` table names. The registry's owner is the domain's title since U16, so the
    module is found from the code, not from the published facts."""
    from mission_control.application.domains import DOMAINS

    for domain in DOMAINS:
        for spec in domain.specs:
            if spec.name != operation:
                continue
            module_path = domain.services[spec.name].partition(":")[0]
            path = "src/" + module_path.replace(".", "/") + ".py"
            for name, entry in modules.items():
                if any(
                    path == held.rstrip("/") or path.startswith(held.rstrip("/") + "/")
                    for held in entry["paths"]
                ):
                    return name
            raise FeatureMapError(f"the service of {operation}, {path}, is in no module")
    raise FeatureMapError(f"the operation {operation} has no spec")


def render_part(
    number: int,
    part: Mapping[str, Any],
    registry: Mapping[str, Any],
    modules: Mapping[str, Mapping[str, Any]],
    routines: Mapping[str, tuple[set[str], set[str]]],
    root: Path,
) -> tuple[str, list[str]]:
    """The part's row of the table, and its section."""
    key = part["key"]
    for name in part["operations"]:
        if name not in registry:
            raise FeatureMapError(f"part {key}: the operation {name} is not in the registry")
    owners = [owning_module(op, modules) for op in part["operations"]]
    names = list(dict.fromkeys([*owners, *part["modules"]]))
    for name in names:
        if name not in modules:
            raise FeatureMapError(f"part {key}: the module {name!r} is not in {MODULES}")
    for function in part["functions"]:
        if function not in routines:
            raise FeatureMapError(f"part {key}: the contract function {function} does not exist")
    tables = sorted(set().union(*(find_tables(routines, f) for f in part["functions"])))
    for table in tables:
        if not (root / CONTRACT / "tables" / f"{table}.sql").is_file():
            raise FeatureMapError(f"part {key}: the table {table} has no file in tables/")
    tests = sorted({acceptance_file(root, modules[name]["specification"]) for name in names})
    examples = part.get("examples", {})
    forms = [missionctl_form(name, registry[name], examples) for name in part["operations"]]
    commands = [*part["dev"], *(form for form in forms if form)]
    commands += [
        f"POST /v1/{'reads' if registry[name]['mode'] == 'read' else 'acts'}/{name}"
        for name, form in zip(part["operations"], forms, strict=True)
        if form is None
    ]
    row = (
        f"| {number} | [{part['title']}](#{key}) "
        f"| {', '.join(code(name) for name in part['operations']) or 'none'} "
        f"| {', '.join(name + ' ' + code(modules[name]['paths'][0]) for name in names)} "
        f"| {', '.join(tables) or 'none'} "
        f"| {', '.join(code(test) for test in tests)} "
        f"| {'<br>'.join(code(command) for command in commands) or 'none'} |"
    )
    section = ["", f'<a id="{key}"></a>', f"### {number}. {part['title']}", "", part["what"]]
    if part["operations"]:
        section.append("")
    for name in part["operations"]:
        entry = registry[name]
        section.append(f"- {code(name)}, {describe_caller(entry)}: {entry['summary']}")
    if names:
        section += [
            "",
            "Modules: " + "; ".join(describe_module(name, modules[name]) for name in names) + ".",
        ]
    files = part.get("files", [])
    for path in files:
        if not (root / path).exists():
            raise FeatureMapError(f"part {key}: the file {path} does not exist")
    if files:
        section += ["", "Tooling: " + ", ".join(code(path) for path in files) + "."]
    return row, section


def describe_module(name: str, entry: Mapping[str, Any]) -> str:
    """A module with its first paths; the code map lists every path."""
    paths = entry["paths"]
    shown = ", ".join(code(path) for path in paths[:SHOWN_PATHS])
    more = f" and {len(paths) - SHOWN_PATHS} more" if len(paths) > SHOWN_PATHS else ""
    return f"{name} ({shown}{more}; tests {', '.join(code(t) for t in entry['tests'])})"


def render_map(
    source: Mapping[str, Any], registry: Mapping[str, Any], root: Path, path: str
) -> str:
    modules = read_modules(root)
    routines = read_contract(root)
    stem = Path(path).stem
    lines = [
        "---",
        "type: Feature Map",
        f'title: "{source["title"]}"',
        f'description: "{source["journey"]}"',
        f"tags: [mission-control, feature-map, {stem}]",
        *(
            ["questions:"] + [f"  - {q}" for q in source.get("questions", [])]
            if source.get("questions")
            else []
        ),
        "---",
        f"# {source['title']}",
        "",
        f"Written by `./dev docs` from `{FEATURES}/{stem}.toml`, the Operation registry,",
        f"`{MODULES}` and the contract package's SQL; never edited by hand. `./dev check` fails",
        "while it is stale or names an operation, a command or a path that no longer exists.",
        "[How the maps are made and read](README.md).",
        "",
        source["journey"],
        "",
        "| # | Part | Operations | Modules (home) | Tables written | Acceptance | Drive it |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    sections: list[str] = []
    for number, part in enumerate(source.get("part", []), start=1):
        row, section = render_part(number, part, registry, modules, routines, root)
        lines.append(row)
        sections += section
    seams = source.get("seam", [])
    for seam in seams:
        lines.append(
            f"| – | [{seam['title']}](#{seam['key']}) | none | none | none | none "
            f"| {seam['status']} |"
        )
    lines += ["", "## The parts", *sections]
    for seam in seams:
        lines += [
            "",
            f'<a id="{seam["key"]}"></a>',
            f"### {seam['title']}",
            "",
            f"**{seam['status']}.** Owned by {seam['owners']}",
            "",
            seam["what"],
        ]
    return "\n".join(lines) + "\n"


def render_operation_index(root: Path, registry: Mapping[str, Any]) -> str:
    """Link every published operation to its declared service, SQL and module tests."""
    from mission_control.application.domains import DOMAINS

    modules = read_modules(root)
    lines = [
        "# Operation index",
        "",
        "Generated by `./dev docs` from the domain bindings and operation registry.",
        "Open an operation for fields, examples and refusals. The service link follows",
        "the domain binding. SQL links are declared dependencies. A dash means none",
        "declared. The module links to its verification commands in the code map.",
        "A listed surface still requires an authorized caller.",
        "",
        "[Workflow journey](spine.md) · [State transitions](../docs/VOCABULARY.md)",
    ]
    seen: set[str] = set()
    for domain in DOMAINS:
        lines += [
            "",
            f"## {domain.title}",
            "",
            domain.question,
            "",
            "| Operation | Mode, caller and surfaces | Service | SQL | Module |",
            "| --- | --- | --- | --- | --- |",
        ]
        for spec in domain.specs:
            name = spec.name
            if name not in registry or name in seen:
                raise FeatureMapError(f"{name} must occur once in both domains and registry")
            seen.add(name)
            module, _, method = domain.services[name].partition(":")
            path = "src/" + module.replace(".", "/") + ".py"
            if not (root / path).is_file():
                raise FeatureMapError(f"{name} has no service file at {path}")
            owner = owning_module(name, modules)
            anchor = owner.lower().replace(" ", "-")
            stores = [f"[{ref}](../{CONTRACT}/{ref.replace('.', '/')}.sql)" for ref in spec.stores]
            lines.append(
                f"| [`{name}`](../docs/operations/{domain.name}.md#{name}) "
                f"| {describe_caller(registry[name])} | [`{method}`](../{path}) "
                f"| {', '.join(stores) or '—'} | [{owner}](../docs/CODE-MAP.md#{anchor}) |"
            )
    missing = sorted(set(registry) - seen)
    if missing:
        raise FeatureMapError(f"registry operations without a domain: {', '.join(missing)}")
    return "\n".join(lines) + "\n"


def render_maps(root: Path, registry: Mapping[str, Any]) -> dict[str, str]:
    """Every map of `features/`: its path and the text its source gives."""
    # Partial generation fixtures can publish registry entries without a feature tree.
    if not (root / FEATURES).is_dir():
        return {}
    maps = {f"{FEATURES}/operations.md": render_operation_index(root, registry)}
    for source_path in sorted((root / FEATURES).glob("*.toml")):
        source = tomllib.loads(source_path.read_text(encoding="utf-8"))
        path = f"{FEATURES}/{source_path.stem}.md"
        try:
            maps[path] = render_map(source, registry, root, path)
        except (KeyError, TypeError) as error:
            raise FeatureMapError(f"{source_path.name}: a part lacks {error}") from None
    return maps
