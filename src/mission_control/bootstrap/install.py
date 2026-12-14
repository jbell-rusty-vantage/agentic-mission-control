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
5. Install the owner and the engine principals.
6. The issuer's Ed25519 key, then its key set, each when missing, each written by rename.
7. Only when the `missionctl` profile does not exist, or with `--mint`: mint the owner's credential.
8. In the same case: write the `missionctl` profile, by rename, readable by its owner only.

`--mint` renews the owner profile offline. With `--agent`, the installer locks the database,
checks the agent principal and writes its delegated profile. The agent acts for the owner, or with
`--for PERSON` for that live scoped person of the tenant: its operations must then be ones the
person holds, and it names its catalog families; a workflow it composes belongs to the person,
whose own catalog grant is checked again when it is sealed. `--operation` scopes the agent to the
named operations; `--tool-profile composer|watcher|operator` scopes it to a profile's tools,
expanded to operation names (`application.domains.PROFILES`, `materialize.profile_operations`)
and written on the principal row as those names alone. Every refusal names `install` in `what`
and prints one envelope on standard error before exiting with status 1.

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
from uuid import uuid5

import psycopg

from mission_control.adapters.local.installation_seed import (
    SeedFile,
    SeedFileRefused,
    read_seed_file,
)
from mission_control.adapters.local.local_issuer_keys import (
    generate_issuer_key,
    public_key_set,
    read_issuer_key,
)
from mission_control.adapters.local.local_issuer_keys import (
    mint_credential as sign_credential,
)
from mission_control.adapters.local.missionctl_profile import profile_path
from mission_control.adapters.postgres.postgres_principal_reads import PostgresPrincipalReads
from mission_control.adapters.postgres.scope import (
    DATABASE_REFUSALS,
    AsyncpgLoginPool,
    read_sqlstate,
)
from mission_control.adapters.postgres.wrappers import functions
from mission_control.application.catalog.catalog_surface import (
    CATALOG_LIST,
    CATALOG_PUT,
    CATALOG_SHOW,
)
from mission_control.application.domains import DOMAINS, PROFILES
from mission_control.application.edge.edge_codes import edge_refusal
from mission_control.application.edge.settings_schema import INSTALLATION, LOGINS
from mission_control.application.edge.startup import contract_range_refusal, settings_refusals
from mission_control.application.ports.faults import StoreUnavailable
from mission_control.bootstrap.process_settings import ProcessSettings, read_settings
from mission_control.bootstrap.serving import (
    RefusedToStart,
    configure_log,
    write_refusals,
)
from mission_control.domain.engine.compiler import release_registries
from mission_control.domain.launch.launch_ids import agent_principal_id_for, engine_principal_id_for
from mission_control.domain.surface.edge_types import PrincipalId, PrincipalKind
from mission_control.domain.surface.materialize import materialize
from mission_control.domain.surface.operation_registry import version_text, version_triple
from mission_control.release import CONTRACT_BELOW, CONTRACT_MIN
from mission_control_db_contract import SchemaVersionError, install, installer_lock
from mission_control_db_contract.install import list_versions, read_held_version

WHAT = "install"
# The owner's credential lives 12 hours, a starting value; 22's sign-in replaces it at step 3.
CREDENTIAL_LIFE = dt.timedelta(hours=12)
# A tenant's application has the form of an installation's name (5.7, 5.9).
APPLICATION = INSTALLATION
SLUG = re.compile(r"^[a-z][a-z0-9-]{0,62}$")
# SQLSTATEs `create_tenant` raises (01, section 8).
TENANT_ID_TAKEN = "MC002"
# A scoped grant: the operation names, and the catalog families, or None for no catalog limit.
Grant = tuple[list[str], list[str] | None]


def profile_grant(profile: str) -> list[str]:
    """Expand a tool profile to the operation names it holds, as the API publishes them.

    Args:
        profile: A key of `PROFILES`.

    Returns:
        The sorted names: the grant written on the agent's principal row.
    """
    published = materialize(DOMAINS, release_registries(), profiles=PROFILES).snapshot
    return list(published.profiles[profile])


def refuse(
    reason: str, code: str = "REQUEST_INVALID", why_key: str | None = None, **words: str
) -> RefusedToStart:
    """The installer's refusal, its `why` chosen by `edge_refusal` from the edge's templates
    (7.6; `edge_codes.WHY`): the sentence under `why_key`, or under the reason."""
    return RefusedToStart(edge_refusal(code, WHAT, reason=reason, why_key=why_key, **words))


# ---------------------------------------------------------------------------- the seed file


def read_seed(path: Path, installation: str) -> SeedFile:
    """Step 1: the seed file of 5.7, read by `read_seed_file`, and held to `MC_INSTALLATION`."""
    try:
        seed = read_seed_file(path)
    except OSError:
        raise refuse("document_unreadable", path=str(path)) from None
    except SeedFileRefused as refused:
        if refused.field:
            key, words = f"seed_{refused.reason}", {"field": refused.field}
        else:
            key, words = "seed_not_a_mapping", {"path": str(path)}
        raise refuse(refused.reason, why_key=key, **words) from None
    if seed.installation != installation:
        raise refuse("installation_mismatch", named=seed.installation, held=installation)
    for field, value, pattern in (
        ("tenant.application", seed.application, APPLICATION),
        ("tenant.slug", seed.slug, SLUG),
    ):
        if not pattern.match(value):
            raise refuse("wrong_type", why_key="seed_wrong_type", field=field)
    return seed


# ------------------------------------------------------------------------ the database steps


def choose_version() -> str:
    """The highest version the contract package holds inside the range this release serves."""
    served: list[str] = []
    for text in list_versions():
        version = version_triple(text)
        if version is not None and CONTRACT_MIN <= version < CONTRACT_BELOW:
            served.append(text)
    if not served:
        refusal = edge_refusal(
            "CONTRACT_VERSION_UNSERVED",
            WHAT,
            why_key="no_served_version",
            min=version_text(CONTRACT_MIN),
            below=version_text(CONTRACT_BELOW),
        )
        raise RefusedToStart(refusal)
    return served[-1]


def install_schema(connection: psycopg.Connection, settings: ProcessSettings) -> tuple[str, str]:
    """Steps 2 and 3, under the lock the caller holds: the version this release serves, and
    what `install` did (`installed` or `unchanged`)."""
    version = choose_version()
    held = read_held_version(connection)
    if held is not None:
        refused = contract_range_refusal(held, WHAT, CONTRACT_MIN, CONTRACT_BELOW)
        if refused is not None:
            raise RefusedToStart(refused)
    try:
        passwords = {login: settings.login_password(login) for login in LOGINS}
        outcome = install(connection, passwords, version)
    except SchemaVersionError as conflict:
        # The database holds another version inside the range: what is done then is 02's.
        refusal = edge_refusal(
            "CONTRACT_VERSION_UNSERVED",
            WHAT,
            why_key="another_version_held",
            version=conflict.held,
            installs=version,
        )
        raise RefusedToStart(refusal) from None
    return version, outcome


async def create_tenant(settings: ProcessSettings, seed: SeedFile) -> None:
    """Step 4: `create_tenant` as `mc_installation`, through its generated wrapper."""
    pool = AsyncpgLoginPool(
        "mc_admin", settings.text("MC_DATABASE_URL_ADMIN"), role="mc_installation"
    )
    try:
        made = await functions.create_tenant(pool, seed.tenant_id, seed.application, seed.slug)
        if made != seed.tenant_id:
            raise refuse("installation_mismatch", named=str(seed.tenant_id), held=str(made))
        await put_principal(
            pool, settings, seed, seed.owner_principal, "person", seed.owner_subject
        )
        await put_principal(
            pool,
            settings,
            seed,
            engine_principal_id_for(seed.tenant_id),
            "service",
            "service:engine",
        )
    except DATABASE_REFUSALS as error:
        if read_sqlstate(error) == TENANT_ID_TAKEN:
            held = f"{seed.tenant_id} for another application or slug"
            named = str(seed.tenant_id)
            raise refuse("installation_mismatch", named=named, held=held) from None
        raise
    finally:
        await pool.close()


# ---------------------------------------------------------------------------------- the files


def write_whole(path: Path, data: bytes, private: bool) -> None:
    """Write under a temporary name and rename, so that a file that exists is whole. A private
    file is created with mode 0600: readable by its owner only on POSIX. Windows has no such mode;
    there the file takes the access of its folder, which this code does not change."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0)
    descriptor = os.open(temporary, flags, 0o600 if private else 0o644)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data)
    if private and os.name == "posix":
        temporary.chmod(0o600)
    temporary.replace(path)


def make_keys(settings: ProcessSettings) -> str:
    """Step 6: the private key when missing, then the key set from it when missing."""
    made = []
    key_file, key_set_file = settings.path("MC_ISSUER_KEY_FILE"), settings.path("MC_ISSUER_JWKS")
    if not key_file.exists():
        text = json.dumps(generate_issuer_key()) + "\n"
        write_whole(key_file, text.encode("utf-8"), private=True)
        made.append("key")
    if not key_set_file.exists():
        key_set = public_key_set(read_issuer_key(key_file))
        text = json.dumps(key_set, indent=2) + "\n"
        write_whole(key_set_file, text.encode("utf-8"), private=False)
        made.append("key set")
    return " and ".join(made) if made else "kept"


async def put_principal(
    pool: AsyncpgLoginPool,
    settings: ProcessSettings,
    seed: SeedFile,
    principal: PrincipalId,
    kind: PrincipalKind,
    subject: str,
) -> None:
    try:
        await functions.put_principal(
            pool, principal, seed.tenant_id, kind, settings.issuer, subject, None
        )
    except DATABASE_REFUSALS as error:
        message = getattr(error, "message", None)
        if read_sqlstate(error) == "MC499" and message in {
            "principal_id_taken",
            "principal_subject_taken",
            "tenant_unknown",
        }:
            held = (
                "no tenant; run mission-control install first"
                if message == "tenant_unknown"
                else "a different principal"
            )
            raise refuse("installation_mismatch", named=subject, held=held) from None
        raise


def mint_credential(
    key_file: Path, issuer: str, subject: str, act: tuple[str, str] | None, life: dt.timedelta
) -> str:
    key = read_issuer_key(key_file)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return sign_credential(key, issuer, subject, dt.datetime.now(dt.UTC), life, act)


def write_profile(
    settings: ProcessSettings, token: str, agent: str | None = None, *, publisher: bool = False
) -> None:
    name = settings.installation if agent is None else f"{settings.installation}-{agent}"
    document = {
        "kind": "publisher" if publisher else ("owner" if agent is None else "agent"),
        "server": settings.text("MC_API_URL"),
        "token": token,
    }
    write_whole(profile_path(name), (json.dumps(document) + "\n").encode(), private=True)


async def mint_agent(
    settings: ProcessSettings,
    seed: SeedFile,
    name: str,
    grant: Grant | None = None,
    publisher: bool = False,
    acting_for: str | None = None,
) -> PrincipalId:
    principal = agent_principal_id_for(seed.tenant_id, name)
    kind: PrincipalKind = "person" if publisher else "agent"
    subject = f"publisher:{name}" if publisher else f"agent:{name}"
    if publisher:
        principal = PrincipalId(uuid5(seed.tenant_id, subject))
    pool = AsyncpgLoginPool(
        "mc_admin", settings.text("MC_DATABASE_URL_ADMIN"), role="mc_installation"
    )
    try:
        if acting_for is not None:
            await check_represented(pool, settings, seed, acting_for, grant)
        if grant is None:
            await put_principal(pool, settings, seed, principal, "agent", subject)
        else:
            operations, items = grant
            await functions.put_scoped_principal(
                pool, principal, seed.tenant_id, kind, settings.issuer, subject, operations, items
            )
        row = await PostgresPrincipalReads(pool).by_subject(settings.issuer, subject)
        if row is None or row.id != principal:
            raise RuntimeError("installed principal missing")
        if row.revoked:
            raise refuse("principal_revoked", agent=name)
        token = mint_credential(
            settings.path("MC_ISSUER_KEY_FILE"),
            settings.issuer,
            subject,
            None if publisher else (settings.issuer, acting_for or seed.owner_subject),
            dt.timedelta(minutes=30) if row.operations is not None else CREDENTIAL_LIFE,
        )
        write_profile(
            settings, token, "publisher-" + name if publisher else name, publisher=publisher
        )
    finally:
        await pool.close()
    return principal


async def check_represented(
    pool: AsyncpgLoginPool,
    settings: ProcessSettings,
    seed: SeedFile,
    person: str,
    grant: Grant | None,
) -> None:
    """`--for`: the represented person is a live scoped person of the seed's tenant, and the
    agent's operations are among the person's (a derived grant never widens, SD-138)."""
    row = await PostgresPrincipalReads(pool).by_subject(settings.issuer, person)
    if (
        row is None
        or row.kind != "person"
        or row.revoked
        or row.tenant != seed.tenant_id
        or row.operations is None
    ):
        raise refuse("wrong_type", field="--for", expected="a live scoped person of this tenant")
    if grant is None or grant[1] is None:
        raise refuse("missing_field", field="--catalog-item")
    wider = sorted(set(grant[0]) - set(row.operations))
    if wider:
        raise refuse(
            "wrong_type",
            field="--operation",
            expected="operations the represented person holds, not " + ", ".join(wider),
        )


def mint_and_write(settings: ProcessSettings, seed: SeedFile, forced: bool) -> str:
    """Steps 7 and 8: only when the profile does not exist, or with `--mint`."""
    if profile_path(settings.installation).exists() and not forced:
        return "kept"
    write_profile(
        settings,
        mint_credential(
            settings.path("MC_ISSUER_KEY_FILE"),
            settings.issuer,
            seed.owner_subject,
            None,
            CREDENTIAL_LIFE,
        ),
    )
    return "written"


# ------------------------------------------------------------------------------------ the run


def unreachable() -> RefusedToStart:
    """The admin login could not reach the database."""
    return refuse("database", "STORE_UNAVAILABLE", why_key="login_unreachable", login="mc_admin")


def run(
    environment: Mapping[str, str],
    forced_mint: bool,
    agent: str | None = None,
    grant: Grant | None = None,
    publisher: bool = False,
    acting_for: str | None = None,
) -> dict[str, str]:
    refused = settings_refusals("install", environment)
    if refused:
        raise RefusedToStart(*refused)
    settings = read_settings("install", environment)
    seed = read_seed(settings.path("MC_INSTALLATION_FILE"), settings.installation)
    if agent is not None:
        if not forced_mint:
            raise refuse("missing_field", field="--mint")
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", agent):
            raise refuse("wrong_type", field="--agent", expected="a valid agent name")
        if not settings.path("MC_ISSUER_KEY_FILE").is_file():
            raise refuse("missing_field", field="MC_ISSUER_KEY_FILE")
    elif forced_mint:
        if not settings.path("MC_ISSUER_KEY_FILE").exists():
            raise refuse("document_unreadable", path=settings.text("MC_ISSUER_KEY_FILE"))
        return {"profile": mint_and_write(settings, seed, forced=True)}
    admin = settings.text("MC_DATABASE_URL_ADMIN")
    try:
        connection = psycopg.connect(admin, autocommit=True, connect_timeout=5)
    except psycopg.OperationalError:
        raise unreachable() from None
    with connection, installer_lock(connection):
        if agent is not None:
            try:
                minted = mint_agent(settings, seed, agent, grant, publisher, acting_for)
                return {"agent": str(asyncio.run(minted))}
            except StoreUnavailable:
                raise unreachable() from None
        version, outcome = install_schema(connection, settings)
        try:
            asyncio.run(create_tenant(settings, seed))
        except StoreUnavailable:
            raise unreachable() from None
        keys = make_keys(settings)
        profile = mint_and_write(settings, seed, forced=False)
    return {
        "schema_version": version,
        "schema": outcome,
        "tenant": str(seed.tenant_id),
        "keys": keys,
        "profile": profile,
    }


def scoped_grant(
    operations: list[str], tool_profile: str | None, catalog_items: list[str]
) -> Grant | None:
    """The grant `--operation`, `--tool-profile` and `--catalog-item` give; None for neither.

    A profile agent given no catalog family has no catalog-item limit (NULL, contract 2.1.0), so
    it sees the catalog its subject sees; an agent given operations keeps a list, empty or not.
    """
    items = sorted(set(catalog_items))
    if tool_profile is not None:
        return profile_grant(tool_profile), items or None
    return (sorted(set(operations)), items) if operations else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mission-control", description=__doc__.splitlines()[0])
    verbs = parser.add_subparsers(dest="verb", required=True)
    verb = verbs.add_parser("install", help="install the schema, the tenant, the keys, the profile")
    verb.add_argument("--mint", action="store_true", help="mint the owner's credential again")
    accounts = verb.add_mutually_exclusive_group()
    accounts.add_argument("--publisher", help="mint a narrowly scoped fixture publisher")
    accounts.add_argument("--agent", help="mint a credential for the named agent")
    verb.add_argument(
        "--for",
        dest="acting_for",
        metavar="PERSON",
        help="The live scoped person (subject) this agent acts for; the owner when omitted",
    )
    verb.add_argument(
        "--catalog-item",
        action="append",
        default=[],
        help="Allow a catalog family (kind:item) for this scoped agent",
    )
    grants = verb.add_mutually_exclusive_group()
    grants.add_argument(
        "--operation",
        action="append",
        default=[],
        help="Allow a registry operation for this scoped agent",
    )
    grants.add_argument(
        "--tool-profile",
        choices=sorted(PROFILES),
        help="Allow the tools of this profile for this scoped agent, expanded to operation names; "
        "with no --catalog-item, the agent sees its tenant's catalog",
    )
    args = parser.parse_args(argv)
    if args.publisher:
        if not args.catalog_item or args.operation or args.tool_profile:
            parser.error("--publisher requires catalog items and uses fixed publishing operations")
        args.agent = args.publisher
        args.operation = sorted(spec.name for spec in (CATALOG_PUT, CATALOG_LIST, CATALOG_SHOW))
    if args.tool_profile and not args.agent:
        parser.error("--tool-profile requires --agent")
    if (args.catalog_item or args.operation) and not (
        args.agent and (args.operation or args.tool_profile)
    ):
        parser.error("Scoped grants require --agent and at least one --operation or --tool-profile")
    if args.acting_for and not (args.agent and not args.publisher and args.catalog_item):
        parser.error("--for requires --agent, a scoped grant and at least one --catalog-item")
    grant = scoped_grant(args.operation, args.tool_profile, args.catalog_item)
    configure_log()
    try:
        done = run(
            os.environ,
            forced_mint=args.mint,
            agent=args.agent,
            grant=grant,
            publisher=bool(args.publisher),
            acting_for=args.acting_for,
        )
    except RefusedToStart as refused:
        write_refusals(refused.refusals, refused.request_id)
        return 1
    except Exception as error:  # any other fault (the contract package's, the database's, a
        # file's): a defect, logged under the request id it is printed with (R-01-62)
        refused_by = RefusedToStart.from_defect(WHAT, error)
        write_refusals(refused_by.refusals, refused_by.request_id)
        return 1
    output = done["agent"] if "agent" in done else json.dumps({"install": "done", **done})
    sys.stdout.write(output + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
