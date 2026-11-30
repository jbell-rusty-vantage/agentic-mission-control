"""The local stack's files, and disposable databases on its PostgreSQL (specification 02, 7.4,
the acceptance file; 15.2).

The stack and its files belong to the working tree that has `main` checked out: from any tree of
a clone, its main tree or a Git worktree, `find_stack_tree` finds that tree through
`git worktree list`. Its generated files are `deployments/local/.generated/`: `local.env`, whose
`MC_DATABASE_URL_ADMIN` is the admin's URL, and `postgres.env`, the stock superuser's password.
These are the one reader and the one finder of them; `./dev`, the `contract` enforcer and the
acceptance walks go through them.

A disposable database is made under a random name by the stock superuser and dropped when its
block ends. It shares the stack's cluster and so its roles. The session variable
`DEV_POSTGRES_URL`, a superuser's URL, names another cluster for the disposable databases: a walk's
scratch clone has no stack of its own (02's BUILD-QUESTIONS.md, entry 21).
"""

from __future__ import annotations

import os
import secrets
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

import psycopg
from psycopg import sql

from mission_control_db_contract.errors import ContractError

GENERATED = Path("deployments") / "local" / ".generated"


def read_env_file(path: Path) -> dict[str, str]:
    """`NAME=value` lines; blank lines and `#` comments skipped, an `export ` and quotes dropped."""
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.removeprefix("export ").partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def find_stack_tree(start: Path) -> Path:
    """The working tree that has `main` checked out, or else the first of `git worktree list`."""
    done = subprocess.run(
        ["git", "-C", str(start), "worktree", "list", "--porcelain"],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    if done.returncode != 0 or not done.stdout.strip():
        raise ContractError(f"{start} is not in a Git working tree, so it has no local stack")
    trees: list[tuple[Path, str]] = []
    path: Path | None = None
    for line in done.stdout.splitlines():
        if line.startswith("worktree "):
            path = Path(line.removeprefix("worktree ")).resolve()
            trees.append((path, ""))
        elif line.startswith("branch ") and path is not None:
            trees[-1] = (path, line.removeprefix("branch "))
    for tree, branch in trees:
        if branch == "refs/heads/main":
            return tree
    return trees[0][0]


def find_generated_folder(start: Path) -> Path:
    """`deployments/local/.generated/` of the stack's tree."""
    return find_stack_tree(start) / GENERATED


def read_stack_file(start: Path, name: str) -> dict[str, str]:
    """One generated env file of the stack, refused when the stack was never brought up."""
    path = find_generated_folder(start) / name
    if not path.is_file():
        raise ContractError(f"{path} is missing: the local stack is not up; run ./dev up")
    return read_env_file(path)


def find_admin_url(start: Path) -> str:
    """The URL of `mc_admin`, the admin role of the stack's database: `local.env`'s
    `MC_DATABASE_URL_ADMIN`."""
    url = read_stack_file(start, "local.env").get("MC_DATABASE_URL_ADMIN")
    if not url:
        raise ContractError("local.env holds no MC_DATABASE_URL_ADMIN: ./dev up --fresh")
    return url


def build_superuser_url(start: Path) -> str:
    """The URL of the stack's stock superuser: the admin's host and port, `postgres.env`'s
    password, the database `postgres`."""
    admin = urlsplit(find_admin_url(start))
    password = read_stack_file(start, "postgres.env").get("POSTGRES_PASSWORD", "")
    netloc = f"postgres:{quote(password, safe='')}@{admin.hostname}:{admin.port}"
    return urlunsplit((admin.scheme, netloc, "/postgres", "", ""))


def find_superuser_url(start: Path) -> str:
    """The superuser that makes disposable databases: `DEV_POSTGRES_URL`, or the stack's."""
    return os.environ.get("DEV_POSTGRES_URL") or build_superuser_url(start)


def replace_database(url: str, database: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, f"/{database}", parts.query, ""))


@contextmanager
def disposable_database(start: Path) -> Iterator[psycopg.Connection]:
    """A new database under a random name, as the superuser; dropped when the block ends."""
    url = find_superuser_url(start)
    name = f"mc_disposable_{secrets.token_hex(6)}"
    try:
        admin = psycopg.connect(url, autocommit=True)
    except psycopg.OperationalError as error:
        raise ContractError(f"the local PostgreSQL does not answer: {error}".strip()) from error
    with admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            with psycopg.connect(replace_database(url, name), autocommit=True) as connection:
                yield connection
        finally:
            admin.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
            )
