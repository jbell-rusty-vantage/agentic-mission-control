"""`mc-db-contract cut` (specification 02, 8, the tool and the cut; 9.5).

`cut <version>` writes the version into the source of `contract_version()`, refuses a version that
lacks a table, a column or a function of the version before with the same first number (rule 5),
generates into a temporary folder, proves it, and only then copies it over `generated/`, the
wrappers in `src` and `versions/<version>/`. A cut that fails leaves the tree as it was, the
version line restored.

The specifications a version was cut from (5.14's `specifications`): those of the version before,
plus each named with `--specification <key>` (rule 2: each later specification's section 8 is a
new version); the spine's eight for the first version (rule 1). Each is hashed from
`DEV_SPECS_DIR/mc/<key>.md` (02's BUILD-QUESTIONS.md, entry 22).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import os
import shutil
import tempfile
from collections.abc import Sequence
from pathlib import Path

from mission_control_db_contract.assemble import assemble_schema
from mission_control_db_contract.errors import ContractError
from mission_control_db_contract.generate import copy_wrappers, generate, read_manifest
from mission_control_db_contract.install import find_version_before, parse_version
from mission_control_db_contract.prove import prove
from mission_control_db_contract.sources import (
    read_schema_shape,
    read_sources,
    write_source_version,
)

# The spine, 00 to 07: the specifications the first version, 1.0.0, is cut from (8, rule 1).
SPINE = (
    "00-canon-and-provenance", "01-architecture", "02-code-organization-and-build-protocol",
    "03-manifest-and-compiler", "04-launch", "05-engine",
    "06-provider-port-and-deep-agents-adapter", "07-record",
)  # fmt: skip


def find_missing_objects(root: Path, version: str, schema_sql: str) -> list[str]:
    """Rule 5: what the version lacks of the version before with the same first number."""
    earlier = find_version_before(version, root / "versions")
    if earlier is None:
        return []
    old_tables, old_functions = read_schema_shape(
        (root / "versions" / earlier / "schema.sql").read_text("utf-8")
    )
    new_tables, new_functions = read_schema_shape(schema_sql)
    lacks = []
    for table, columns in sorted(old_tables.items()):
        if table not in new_tables:
            lacks.append(f"cut: {version} lacks the table {table} of {earlier}")
        else:
            lacks += [
                f"cut: {version} lacks the column {table}.{c} of {earlier}"
                for c in sorted(columns - new_tables[table])
            ]
    lacks += [
        f"cut: {version} lacks the function {f} of {earlier}"
        for f in sorted(old_functions - new_functions)
    ]
    return lacks


def list_specification_keys(root: Path, version: str, named: Sequence[str]) -> list[str]:
    """The keys a version is cut from: the version before's, or the spine's, then those named."""
    earlier = find_version_before(version, root / "versions")
    keys: list[str] = list(SPINE)
    if earlier is not None:
        listed = read_manifest(root / "versions" / earlier).get("specifications", [])
        if not isinstance(listed, list):
            raise ContractError(f"versions/{earlier}/manifest.json: specifications is no list")
        keys = [str(entry["key"]) for entry in listed if isinstance(entry, dict)]
    return keys + [key for key in named if key not in keys]


def hash_specifications(keys: Sequence[str]) -> list[dict[str, str]]:
    """Each specification named and the SHA-256 of its assembled file, from DEV_SPECS_DIR."""
    specs = os.environ.get("DEV_SPECS_DIR")
    if not specs:
        raise ContractError(
            "DEV_SPECS_DIR is not set: a cut names the specifications it was cut from"
        )
    found = []
    for key in keys:
        path = Path(specs) / "mc" / f"{key}.md"
        if not path.is_file():
            raise ContractError(
                f"{path} is missing: a cut hashes each specification it is cut from"
            )
        found.append({"key": key, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    return found


def cut(root: Path, version: str, repository: Path | None, named: Sequence[str] = ()) -> list[str]:
    """Cut `version` from the package at `root`. Returns the lines that refuse it; none when cut."""
    parse_version(version)
    if (root / "versions" / version).exists():
        return [f"cut: versions/{version} exists already; a version is cut once"]
    specifications = hash_specifications(list_specification_keys(root, version, named))
    before = write_source_version(root, version)
    try:
        lacks = find_missing_objects(root, version, assemble_schema(read_sources(root)))
        if lacks:
            raise _Refused(lacks)
        header: dict[str, object] = {
            "version": version,
            "cut_at": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "specifications": specifications,
        }
        with tempfile.TemporaryDirectory(prefix="mc-cut-") as folder:
            candidate = generate(root, Path(folder) / "generated", cut=header)
            lines = prove(candidate, version, root)
            if lines:
                raise _Refused(lines)
            target = root / "generated"
            # The manifest hashes contract_version.sql as cut: the version line stays written.
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(candidate, target)
            release = root / "versions" / version
            release.mkdir(parents=True)
            for name in ("roles.sql", "schema.sql", "manifest.json"):
                shutil.copyfile(candidate / name, release / name)
            if repository is not None:
                copy_wrappers(candidate, repository)
    except _Refused as refused:
        (root / "functions" / "contract_version.sql").write_bytes(before.encode("utf-8"))
        return refused.lines
    except BaseException:
        (root / "functions" / "contract_version.sql").write_bytes(before.encode("utf-8"))
        raise
    return []


class _Refused(Exception):
    def __init__(self, lines: list[str]) -> None:
        super().__init__("\n".join(lines))
        self.lines = lines
