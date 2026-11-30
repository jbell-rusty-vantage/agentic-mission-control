"""`mc-db-contract`: the tool of the database contract package (specification 02, section 8).

    mc-db-contract generate [--root P]                  the sources into generated/ and the wrappers in src
    mc-db-contract cut <version> [--root P]             a schema version: generate, prove, then copy
    mc-db-contract prove [--generated F] [--root P]     install and check generated/ on a disposable database
    mc-db-contract check <database>                     01's contract check on the database named (a URL)

The function the installer imports is `mission_control_db_contract.install(connection, logins,
version)`, with `installer_lock(connection)`. A disposable database is made on the local PostgreSQL by
its stock superuser (`deployments/local/.generated/postgres.env`), or on the cluster `DEV_POSTGRES_URL`
names. Exit codes: 0 passed, 1 refused or a rule broken (each line printed), 2 could not run.
"""  # noqa: E501
# The docstring above is `--help` verbatim (RawDescriptionHelpFormatter), so it is not re-wrapped.

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import psycopg

from mission_control_db_contract.check import run_check
from mission_control_db_contract.cut import cut, prove, prove_check_only, read_manifest
from mission_control_db_contract.errors import ContractError
from mission_control_db_contract.generate import copy_wrappers, generate
from mission_control_db_contract.sources import read_source_version, read_sources

PACKAGE_ROOT = Path(__file__).resolve().parents[2]


def repository_of(root: Path) -> Path | None:
    """The repository whose `src/` takes the wrappers: the package's own, never a planted root's."""
    candidate = root.resolve().parents[1]
    return candidate if (candidate / "src" / "mission_control").is_dir() else None


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    parser = argparse.ArgumentParser(
        prog="mc-db-contract",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="verb", required=True)
    p_generate = sub.add_parser("generate", help="the sources into generated/")
    p_generate.add_argument("--root", type=Path, default=PACKAGE_ROOT)
    p_cut = sub.add_parser("cut", help="cut a schema version")
    p_cut.add_argument("version")
    p_cut.add_argument("--root", type=Path, default=PACKAGE_ROOT)
    p_prove = sub.add_parser("prove", help="prove generated/ on a disposable database")
    p_prove.add_argument(
        "--generated", type=Path, help="install this folder and run the check only"
    )
    p_prove.add_argument("--root", type=Path, default=PACKAGE_ROOT)
    p_check = sub.add_parser("check", help="the contract check on a database")
    p_check.add_argument("database", help="a PostgreSQL URL")
    p_check.add_argument(
        "--root", type=Path, default=PACKAGE_ROOT, help="the package whose declarations hold"
    )
    args = parser.parse_args(argv)
    try:
        lines = run(args)
    except ContractError as error:
        print(f"mc-db-contract {args.verb}: {error}", file=sys.stderr)
        return 1
    except psycopg.Error as error:
        print(f"mc-db-contract {args.verb}: could not run: {error}".strip(), file=sys.stderr)
        return 2
    for line in lines:
        print(line)
    return 1 if lines else 0


def run(args: argparse.Namespace) -> list[str]:
    root = args.root.resolve()
    if args.verb == "generate":
        target = generate(root, root / "generated")
        repository = repository_of(root)
        if repository is not None:
            copy_wrappers(target, repository)
        return []
    if args.verb == "cut":
        return cut(root, args.version, repository_of(root))
    if args.verb == "prove":
        if args.generated is not None:
            return prove_check_only(PACKAGE_ROOT, args.generated.resolve())
        generated = root / "generated"
        version = read_manifest(generated).get("version") or read_source_version(root)
        return prove(PACKAGE_ROOT, generated, str(version), root)
    with psycopg.connect(args.database, autocommit=True) as connection:
        return run_check(connection, read_sources(root))


if __name__ == "__main__":
    sys.exit(main())
