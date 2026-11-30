"""The installer, `mission-control install [--mint]` (01, 7.9; R-01-13).

It brings an empty database to the state the four processes need: the schema, the roles and logins,
the first tenant, the issuer's keys and the owner's `missionctl` profile. It is not a process that
serves and not an operation: it runs before any credential exists. Every step first looks for what
it would make and does nothing when it is there, so a second run changes nothing that exists but
each login's password, which it sets to the one its setting holds.

1. Read the settings and the seed file (5.7).
2. Connect with `MC_DATABASE_URL_ADMIN`, take the installer's lock and hold it to the end of step 8.
3. The contract package's `install`, with each login's password: the schema version this release
   serves. This file is the one place in `mission_control` that imports the contract package.
4. `create_tenant` with the seed file's tenant, as `mc_installation`.
5. (From build step 2: the owner into 04's principal table.)
6. The issuer's Ed25519 key, then its key set, each when missing, each written by rename.
7. Only when the `missionctl` profile does not exist, or with `--mint`: mint the owner's credential.
8. In the same case: write the `missionctl` profile, by rename, readable by its owner only.

`--mint` runs steps 7 and 8 alone: no database, no lock. Every refusal is in the refusal shape, with
`install` in the place of `what`, printed as one envelope on standard error, and the exit is 1.

Steps 7 and 8 are an accepted stand-in of build step 1 (01, 2.4): 22's browser sign-in replaces
them at build step 3.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import os
import re
import sys
import warnings
from collections.abc import Mapping
from pathlib import Path

import asyncpg
import psycopg

from mission_control.adapters.local.local_issuer_keys import (
    generate_issuer_key,
    mint_credential,
    public_key_set,
    read_issuer_key,
)
from mission_control.adapters.local.seed_principals import (
    SeedFile,
    SeedFileRefused,
    read_seed_file,
)
from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.adapters.postgres.wrappers import functions
from mission_control.application.edge.edge_codes import edge_refusal
from mission_control.application.edge.startup import (
    contract_range_refusal,
    refusal_line,
    settings_refusals,
)
from mission_control.application.ports.faults import StoreUnavailable
from mission_control.bootstrap.settings import InstallSettings, read_install_settings
from mission_control.domain.surface.edge_types import Refusal
from mission_control.release import CONTRACT_BELOW, CONTRACT_MIN
from mission_control_db_contract import ContractError, SchemaVersionError, install, installer_lock
from mission_control_db_contract.install import list_versions, parse_version, read_held_version

WHAT = "install"
# The owner's credential lives 12 hours, a starting value; 22's sign-in replaces it at step 3.
CREDENTIAL_LIFE = dt.timedelta(hours=12)
APPLICATION = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
SLUG = re.compile(r"^[a-z][a-z0-9-]{0,62}$")
# SQLSTATEs `create_tenant` raises (01, section 8).
TENANT_ID_TAKEN = "MC002"


class InstallRefused(Exception):
    """The installer refuses: it prints the refusals and exits 1."""

    def __init__(self, *refusals: Refusal) -> None:
        super().__init__(refusals[0].why)
        self.refusals = refusals


def refuse(why: str, reason: str, code: str = "REQUEST_INVALID") -> InstallRefused:
    return InstallRefused(edge_refusal(code, WHAT, reason=reason, why=why))


# ---------------------------------------------------------------------------- the seed file

SEED_WHY = {
    "missing_field": "The seed file lacks the field `{field}`.",
    "unknown_field": "The seed file has a field `{field}` that the installer does not take.",
    "wrong_type": "The field `{field}` of the seed file is not well formed.",
}


def read_seed(path: Path, installation: str) -> SeedFile:
    """Step 1: the seed file of 5.7, read by `read_seed_file`, and held to `MC_INSTALLATION`."""
    try:
        seed = read_seed_file(path)
    except OSError:
        raise refuse(f"The file `{path}` could not be read.", "document_unreadable") from None
    except SeedFileRefused as refused:
        if refused.field:
            why = SEED_WHY[refused.reason].format(field=refused.field)
        else:
            why = f"The seed file `{path}` is not a YAML mapping that a manifest's rules allow."
        raise refuse(why, refused.reason) from None
    if seed.installation != installation:
        named, held = seed.installation, installation
        why = f"The seed file names `{named}`, and the installation holds `{held}`."
        raise refuse(why, "installation_mismatch")
    for field, value, pattern in (
        ("tenant.application", seed.application, APPLICATION),
        ("tenant.slug", seed.slug, SLUG),
    ):
        if not pattern.match(value):
            raise refuse(SEED_WHY["wrong_type"].format(field=field), "wrong_type")
    return seed


# ------------------------------------------------------------------------ the database steps


def choose_version() -> str:
    """The highest version the contract package holds inside the range this release serves."""
    served = [v for v in list_versions() if CONTRACT_MIN <= parse_version(v) < CONTRACT_BELOW]
    if not served:
        low = ".".join(map(str, CONTRACT_MIN))
        high = ".".join(map(str, CONTRACT_BELOW))
        why = (
            f"The contract package holds no schema version from `{low}` up to, not including,"
            f" `{high}`."
        )
        raise InstallRefused(edge_refusal("CONTRACT_VERSION_UNSERVED", WHAT, why=why))
    return served[-1]


def install_schema(connection: psycopg.Connection, settings: InstallSettings) -> str:
    """Steps 2 and 3, under the lock the caller holds: the version this release serves."""
    version = choose_version()
    held = read_held_version(connection)
    if held is not None:
        refused = contract_range_refusal(held, WHAT, CONTRACT_MIN, CONTRACT_BELOW)
        if refused is not None:
            raise InstallRefused(refused)
    try:
        outcome = install(connection, settings.login_passwords, version)
    except SchemaVersionError:
        # The database holds another version inside the range: what is done then is 02's.
        why = f"The database is at contract version `{held}`; this release installs `{version}`."
        raise InstallRefused(edge_refusal("CONTRACT_VERSION_UNSERVED", WHAT, why=why)) from None
    return f"{version} {outcome}"


async def create_tenant(settings: InstallSettings, seed: SeedFile) -> None:
    """Step 4: `create_tenant` as `mc_installation`, through its generated wrapper."""
    pool = AsyncpgLoginPool("mc_admin", settings.admin_url, role="mc_installation")
    try:
        made = await functions.create_tenant(pool, seed.tenant_id, seed.application, seed.slug)
    except asyncpg.PostgresError as error:
        if getattr(error, "sqlstate", None) == TENANT_ID_TAKEN:
            why = (
                f"The seed file names `{seed.tenant_id}`, and the installation holds it with"
                " another application or slug."
            )
            raise refuse(why, "installation_mismatch") from None
        raise
    finally:
        await pool.close()
    if made != seed.tenant_id:
        why = (
            f"The seed file names `{seed.tenant_id}`, and the installation holds `{made}` for"
            f" `{seed.application}` and `{seed.slug}`."
        )
        raise refuse(why, "installation_mismatch")


# ---------------------------------------------------------------------------------- the files


def write_private(path: Path, data: bytes) -> None:
    """Write under a temporary name and rename, so that a file that exists is whole; readable by
    its owner only (0600 on POSIX; on Windows the file keeps its folder's owner-only access)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0)
    descriptor = os.open(temporary, flags, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data)
    if os.name == "posix":
        temporary.chmod(0o600)
    temporary.replace(path)


def make_keys(settings: InstallSettings) -> str:
    """Step 6: the private key when missing, then the key set from it when missing."""
    made = []
    if not settings.issuer_key_file.exists():
        text = json.dumps(generate_issuer_key()) + "\n"
        write_private(settings.issuer_key_file, text.encode("utf-8"))
        made.append("key")
    if not settings.issuer_jwks.exists():
        key_set = public_key_set(read_issuer_key(settings.issuer_key_file))
        text = json.dumps(key_set, indent=2) + "\n"
        write_private(settings.issuer_jwks, text.encode("utf-8"))
        made.append("key set")
    return " and ".join(made) if made else "kept"


def profile_path(installation: str) -> Path:
    """The owner's `missionctl` profile, `<home>/.missionctl/<installation>.json` (5.8)."""
    return Path.home() / ".missionctl" / f"{installation}.json"


def mint(settings: InstallSettings, subject: str, now: dt.datetime) -> str:
    """Step 7: the owner's credential, signed with EdDSA by the local issuer, for 12 hours."""
    key = read_issuer_key(settings.issuer_key_file)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # joserfc marks EdDSA deprecated by RFC 9864; 01 names it
        return mint_credential(key, settings.issuer, subject, now, CREDENTIAL_LIFE)


def write_profile(settings: InstallSettings, token: str) -> None:
    """Step 8: `server` and `token`, and no other key."""
    text = json.dumps({"server": settings.api_url, "token": token}) + "\n"
    write_private(profile_path(settings.installation), text.encode("utf-8"))


def mint_and_write(settings: InstallSettings, seed: SeedFile, forced: bool) -> str:
    """Steps 7 and 8: only when the profile does not exist, or with `--mint`."""
    if profile_path(settings.installation).exists() and not forced:
        return "kept"
    write_profile(settings, mint(settings, seed.owner_subject, dt.datetime.now(dt.UTC)))
    return "written"


# ------------------------------------------------------------------------------------ the run


def run(environment: Mapping[str, str], forced_mint: bool) -> dict[str, str]:
    refused = settings_refusals("install", environment)
    if refused:
        raise InstallRefused(*refused)
    settings = read_install_settings(environment)
    seed = read_seed(settings.installation_file, settings.installation)
    if forced_mint:
        if not settings.issuer_key_file.exists():
            why = f"The file `{settings.issuer_key_file}` could not be read."
            raise refuse(why, "document_unreadable")
        return {"profile": mint_and_write(settings, seed, forced=True)}
    try:
        connection = psycopg.connect(settings.admin_url, autocommit=True, connect_timeout=5)
    except psycopg.OperationalError:
        why = "The login `mc_admin` could not reach the database."
        raise refuse(why, "database", "STORE_UNAVAILABLE") from None
    with connection, installer_lock(connection):
        schema = install_schema(connection, settings)
        try:
            asyncio.run(create_tenant(settings, seed))
        except StoreUnavailable:
            why = "The login `mc_admin` could not reach the database."
            raise refuse(why, "database", "STORE_UNAVAILABLE") from None
        keys = make_keys(settings)
        profile = mint_and_write(settings, seed, forced=False)
    return {"schema": schema, "tenant": str(seed.tenant_id), "keys": keys, "profile": profile}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mission-control", description=__doc__.splitlines()[0])
    verbs = parser.add_subparsers(dest="verb", required=True)
    verb = verbs.add_parser("install", help="install the schema, the tenant, the keys, the profile")
    verb.add_argument("--mint", action="store_true", help="mint the owner's credential again")
    args = parser.parse_args(argv)
    try:
        done = run(os.environ, forced_mint=args.mint)
    except InstallRefused as refused:
        sys.stderr.write(refusal_line(refused.refusals) + "\n")
        return 1
    except ContractError as error:
        why = f"The contract package refused the install: {error}"
        sys.stderr.write(refusal_line((edge_refusal("INTERNAL_ERROR", WHAT, why=why),)) + "\n")
        return 1
    sys.stdout.write(json.dumps({"install": "done", **done}) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
