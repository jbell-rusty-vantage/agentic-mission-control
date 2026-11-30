"""Disposable databases on the local PostgreSQL (specification 02, 7.4, the acceptance file;
15.2).

A disposable database is made under a random name by the local stack's stock superuser, whose
password is the generated `postgres.env`, and dropped when its block ends. It shares the stack's
cluster and so its roles. The stack's files are those of the working tree that has `main` checked
out (`git worktree list`); the session variable `DEV_POSTGRES_URL`, a superuser's URL, names
another cluster instead.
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
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    return values


def main_tree(start: Path) -> Path:
    """The working tree that has `main` checked out, or the first of `git worktree list`."""
    done = subprocess.run(
        ["git", "-C", str(start), "worktree", "list", "--porcelain"],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    if done.returncode != 0:
        raise ContractError(f"{start} is not in a Git working tree; set DEV_POSTGRES_URL")
    trees: list[tuple[Path, str]] = []
    path: Path | None = None
    for line in done.stdout.splitlines():
        if line.startswith("worktree "):
            path = Path(line.removeprefix("worktree "))
        elif line.startswith("branch ") and path is not None:
            trees.append((path, line.removeprefix("branch ")))
    for tree, branch in trees:
        if branch == "refs/heads/main":
            return tree
    first = done.stdout.splitlines()[0].removeprefix("worktree ")
    return Path(first)


def superuser_url(start: Path) -> str:
    """The stock superuser's URL of the local PostgreSQL."""
    override = os.environ.get("DEV_POSTGRES_URL")
    if override:
        return override
    generated = main_tree(start) / GENERATED
    local_env, postgres_env = generated / "local.env", generated / "postgres.env"
    for path in (local_env, postgres_env):
        if not path.is_file():
            raise ContractError(f"{path} is missing: the local stack is not up; run ./dev up")
    admin = urlsplit(read_env_file(local_env)["MC_DATABASE_URL_ADMIN"])
    password = read_env_file(postgres_env)["POSTGRES_PASSWORD"]
    netloc = f"postgres:{quote(password, safe='')}@{admin.hostname}:{admin.port}"
    return urlunsplit((admin.scheme, netloc, "/postgres", "", ""))


def with_database(url: str, database: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, f"/{database}", parts.query, ""))


@contextmanager
def disposable_database(start: Path) -> Iterator[psycopg.Connection]:
    """A new database under a random name, as the superuser; dropped when the block ends."""
    url = superuser_url(start)
    name = f"mc_disposable_{secrets.token_hex(6)}"
    try:
        admin = psycopg.connect(url, autocommit=True)
    except psycopg.OperationalError as error:
        raise ContractError(f"the local PostgreSQL does not answer: {error}".strip()) from error
    with admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            with psycopg.connect(with_database(url, name), autocommit=True) as connection:
                yield connection
        finally:
            admin.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
            )
