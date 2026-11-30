"""`prove` and `cut` (specification 02, 8, the tool and the cut; 9.5).

`prove` installs a `generated/` folder on a disposable database and runs the contract check;
installs the same version again, which must change nothing; and tries the version before, which
must be refused, when one is before it. `prove --generated` installs a folder and runs the check
only (AC-5).

`cut <version>` writes the version into the source of `contract_version()`, refuses a version that
lacks a table, a column or a function of the version before with the same first number (rule 5),
generates into a temporary folder, proves it, and only then copies it over `generated/`, the
wrappers in `src` and `versions/<version>/`. A cut that fails leaves the tree as it was, the
version line restored.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path

import psycopg

from mission_control_db_contract.check import run_check
from mission_control_db_contract.disposable import disposable_database
from mission_control_db_contract.errors import ContractError, InstallRefused
from mission_control_db_contract.generate import copy_wrappers, generate
from mission_control_db_contract.install import install_from
from mission_control_db_contract.sources import (
    read_source_version,
    read_sources,
    schema_shape,
    write_source_version,
)

SPINE = (
    "00-canon-and-provenance", "01-architecture", "02-code-organization-and-build-protocol",
    "03-manifest-and-compiler", "04-launch", "05-engine",
    "06-provider-port-and-deep-agents-adapter", "07-record",
)  # fmt: skip


def parse_version(text: str) -> tuple[int, int, int]:
    parts = text.split(".")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        raise ContractError(f"{text} is not a version <major>.<minor>.<patch>")
    return int(parts[0]), int(parts[1]), int(parts[2])


def version_before(root: Path, version: str) -> str | None:
    """The highest version of `versions/` below `version` with the same first number."""
    wanted = parse_version(version)
    folder = root / "versions"
    found = (
        [
            parse_version(p.name)
            for p in folder.iterdir()
            if p.is_dir() and (p / "schema.sql").is_file()
        ]
        if folder.is_dir()
        else []
    )
    earlier = [v for v in found if v < wanted and v[0] == wanted[0]]
    return ".".join(map(str, max(earlier))) if earlier else None


def _catalog_fingerprint(connection: psycopg.Connection) -> str:
    """What an install could change: the schema's objects, their definitions, owners and grants."""
    rows = connection.execute(
        "SELECT 'class', c.relname, c.relkind::text, pg_get_userbyid(c.relowner),"
        " coalesce(c.relacl::text, '')"
        " FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
        " WHERE n.nspname = 'mission_control'"
        " UNION ALL SELECT 'proc', p.proname, pg_get_functiondef(p.oid),"
        " pg_get_userbyid(p.proowner),"
        " coalesce(p.proacl::text, '') FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace"
        " WHERE n.nspname = 'mission_control'"
        " UNION ALL SELECT 'policy', tablename || '.' || policyname,"
        " coalesce(qual, ''), roles::text,"
        " coalesce(with_check, '') FROM pg_policies WHERE schemaname = 'mission_control'"
        " UNION ALL SELECT 'schema', nspname, '', pg_get_userbyid(nspowner),"
        " coalesce(nspacl::text, '')"
        " FROM pg_namespace WHERE nspname = 'mission_control' ORDER BY 1, 2"
    ).fetchall()
    return hashlib.sha256(repr(rows).encode()).hexdigest()


def prove_check_only(package_root: Path, generated: Path) -> list[str]:
    """`prove --generated <folder>`: install the folder, run the contract check, return its
    lines."""
    root = generated.parent
    sources = read_sources(root)
    version = read_source_version(root)
    with disposable_database(package_root) as connection:
        # The install and the check share one transaction, rolled back at the end: roles are the
        # cluster's, and a planted package that changes one (no_bypass) leaves nothing behind.
        with connection.transaction(force_rollback=True):
            install_from(connection, {}, generated, version)
            return run_check(connection, sources)


def prove(package_root: Path, generated: Path, version: str, sources_root: Path) -> list[str]:
    """The whole proof of a version. Returns the lines that fail it; none when it passes."""
    sources = read_sources(sources_root)
    with disposable_database(package_root) as connection:
        install_from(connection, {}, generated, version)
        lines = run_check(connection, sources)
        if lines:
            return lines
        before = _catalog_fingerprint(connection)
        if install_from(connection, {}, generated, version) != "unchanged":
            return [f"prove: a second install of {version} installed again"]
        if _catalog_fingerprint(connection) != before:
            return [f"prove: a second install of {version} changed the schema"]
        earlier = version_before(sources_root, version)
        if earlier is not None:
            try:
                install_from(connection, {}, sources_root / "versions" / earlier, earlier)
            except InstallRefused as refused:
                if refused.held != version or refused.asked != earlier:
                    return [
                        f"prove: the refusal of {earlier} named {refused.held} and {refused.asked}"
                    ]
            else:
                return [f"prove: {earlier} was installed over {version}, and must be refused"]
    return []


def only_adds(root: Path, version: str, schema_sql: str) -> list[str]:
    """Rule 5: what the version lacks of the version before with the same first number."""
    earlier = version_before(root, version)
    if earlier is None:
        return []
    old_tables, old_functions = schema_shape(
        (root / "versions" / earlier / "schema.sql").read_text("utf-8")
    )
    new_tables, new_functions = schema_shape(schema_sql)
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


def spec_hashes() -> list[dict[str, str]]:
    """Each specification of the spine and the SHA-256 of its assembled file, from DEV_SPECS_DIR."""
    specs = os.environ.get("DEV_SPECS_DIR")
    if not specs:
        raise ContractError(
            "DEV_SPECS_DIR is not set: a cut names the specifications it was cut from"
        )
    found = []
    for key in SPINE:
        path = Path(specs) / "mc" / f"{key}.md"
        if not path.is_file():
            raise ContractError(f"{path} is missing: a cut hashes each specification of the spine")
        found.append({"key": key, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    return found


def cut(root: Path, version: str, repository: Path | None) -> list[str]:
    """Cut `version` from the package at `root`. Returns the lines that refuse it; none when cut."""
    parse_version(version)
    if (root / "versions" / version).exists():
        return [f"cut: versions/{version} exists already; a version is cut once"]
    specifications = spec_hashes()
    before = write_source_version(root, version)
    try:
        from mission_control_db_contract.assemble import assemble_schema

        lacks = only_adds(root, version, assemble_schema(read_sources(root)))
        if lacks:
            raise _Refused(lacks)
        header: dict[str, object] = {
            "version": version,
            "cut_at": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "specifications": specifications,
        }
        with tempfile.TemporaryDirectory(prefix="mc-cut-") as folder:
            candidate = generate(root, Path(folder) / "generated", cut=header)
            lines = prove(root, candidate, version, root)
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


def read_manifest(generated: Path) -> dict[str, object]:
    loaded = json.loads((generated / "manifest.json").read_text(encoding="utf-8"))
    return loaded if isinstance(loaded, dict) else {}
