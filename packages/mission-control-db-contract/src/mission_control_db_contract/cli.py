"""`mc-db-contract`: the tool of the database contract package (specification 02, section 8).

    mc-db-contract generate [--root P]                  the sources into generated/ and the wrappers in src
    mc-db-contract cut <version> [--root P] [--specification KEY]...
                                                        a schema version: generate, prove, then copy
    mc-db-contract prove [--generated F] [--root P]     install and check generated/ on a disposable database
    mc-db-contract check [<database>] [--root P]        01's contract check on the database named (a URL),
                                                        or on the local stack's
    mc-db-contract install <version> --url-env NAME     install the version on the database whose admin URL
                                                        is in the variable NAME, or upgrade an earlier one
                                                        to it; prints one JSON line (another application's
                                                        installer, e.g. the AI Engineer database contract)

`--root` is the package's root; it defaults to this package's own when the tool runs from a clone,
and is required when it runs from a wheel. The function the installer imports is
`mission_control_db_contract.install(connection, logins, version)`, with
`installer_lock(connection)`. A disposable database is made on the local stack's PostgreSQL by its
stock superuser (`deployments/local/.generated/postgres.env` of the working tree that has `main`
checked out), or on the cluster `DEV_POSTGRES_URL` names. Exit codes: 0 passed, 1 refused or a
rule broken (each line printed), 2 could not run.
"""  # noqa: E501
# The docstring above is `--help` verbatim (RawDescriptionHelpFormatter), so it is not re-wrapped.

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import psycopg

from mission_control_db_contract.check import run_check, run_install_check
from mission_control_db_contract.cut import cut
from mission_control_db_contract.disposable import find_admin_url
from mission_control_db_contract.errors import ContractError
from mission_control_db_contract.generate import copy_wrappers, generate, read_manifest
from mission_control_db_contract.install import find_package_root, install, read_held_version
from mission_control_db_contract.prove import prove, prove_generated
from mission_control_db_contract.prove_upgrade import prove_upgrade
from mission_control_db_contract.sources import read_source_version, read_sources
from mission_control_db_contract.upgrade import TARGET as UPGRADE_TARGET
from mission_control_db_contract.upgrade import upgrade


def find_repository(root: Path) -> Path | None:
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
    root_help = "the package's root (default: this package's, in a clone)"
    sub.add_parser("prove-upgrade", help="prove all supported upgrades on disposable databases")
    sub.add_parser("upgrade", help="upgrade the configured local stack, preserving data")
    p_generate = sub.add_parser("generate", help="the sources into generated/")
    p_generate.add_argument("--root", type=Path, help=root_help)
    p_cut = sub.add_parser("cut", help="cut a schema version")
    p_cut.add_argument("version")
    p_cut.add_argument("--root", type=Path, help=root_help)
    p_cut.add_argument(
        "--specification",
        action="append",
        default=[],
        metavar="KEY",
        help="a specification this version is cut from beside the version before's",
    )
    p_prove = sub.add_parser("prove", help="prove generated/ on a disposable database")
    p_prove.add_argument(
        "--generated", type=Path, help="install this folder and run the check only"
    )
    p_prove.add_argument("--root", type=Path, help=root_help)
    p_install = sub.add_parser("install", help="install or upgrade a version on a database")
    p_install.add_argument("version")
    p_install.add_argument(
        "--url-env", required=True, metavar="NAME", help="the variable holding the admin URL"
    )
    p_check = sub.add_parser("check", help="the contract check on a database")
    p_check.add_argument(
        "database", nargs="?", help="a PostgreSQL URL (default: the local stack's admin)"
    )
    p_check.add_argument("--root", type=Path, help="the package whose declarations hold")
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


def find_root(given: Path | None) -> Path:
    if given is not None:
        return given.resolve()
    own = find_package_root()
    if own is None:
        raise ContractError("--root is required: this tool runs from a wheel, outside a clone")
    return own


def run(args: argparse.Namespace) -> list[str]:
    if args.verb == "prove-upgrade":
        prove_upgrade(find_root(None))
        return []
    if args.verb == "upgrade":
        with psycopg.connect(find_admin_url(Path.cwd()), autocommit=True) as connection:
            print(upgrade(connection))
        return []
    if args.verb == "install":
        return install_verb(args.version, args.url_env)
    if args.verb == "prove" and args.generated is not None:
        return prove_generated(args.generated.resolve())
    root = find_root(args.root)
    if args.verb == "generate":
        target = generate(root, root / "generated")
        repository = find_repository(root)
        if repository is not None:
            copy_wrappers(target, repository)
        return []
    if args.verb == "cut":
        return cut(root, args.version, find_repository(root), args.specification)
    if args.verb == "prove":
        generated = root / "generated"
        version = read_manifest(generated).get("version") or read_source_version(root)
        return prove(generated, str(version), root)
    database = args.database or find_admin_url(Path.cwd())
    with psycopg.connect(database, autocommit=True) as connection:
        return run_check(connection, read_sources(root))


def install_verb(version: str, url_env: str) -> list[str]:
    """Install `version` on an empty database, or upgrade the held one to it (the upgrade's
    target only), then run the contract check. The URL is read from the environment by name,
    never from the command line. One JSON line on standard output."""
    url = os.environ.get(url_env)
    if not url:
        raise ContractError(f"the variable {url_env} is not set")
    with psycopg.connect(url, autocommit=True) as connection:
        held = read_held_version(connection)
        if held is None or held == version:
            outcome: str = install(connection, {}, version)
        elif version == UPGRADE_TARGET:
            outcome = upgrade(connection)
        else:
            raise ContractError(f"the database holds {held}; no upgrade to {version}")
        if read_held_version(connection) != version:
            raise ContractError("installation did not establish the requested version")
        issues = run_install_check(connection, read_sources(find_root(None)), version)
        if issues:
            return issues
        after = read_held_version(connection)
    print(json.dumps({"held_before": held, "outcome": outcome, "version": after}))
    return []


if __name__ == "__main__":
    sys.exit(main())
