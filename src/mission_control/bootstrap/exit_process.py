"""The exit, `python -m mission_control.bootstrap.exit_process` (10, 7.8): the fifth process.

It serves the networked sandboxes of Mission Control's own sandbox provider and nothing else
(R-10-25), on the login `mc_exit`. It runs as one container, `mc-exit`, joined to every networked
sandbox's own network and to one network with a route out. Its health answer is at
`MC_EXIT_HEALTH_BIND`, inside the container only (rule 5). Start-up checks (rule 7): the database
and the contract version, as every process; the two key files parse; and where `MC_PRODUCTION` is
true, an empty `MC_OWN_HOSTS` and a fixture setting present are refused (rules 3 and 8).
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import certifi

from mission_control.adapters.postgres.postgres_exit import PostgresExit
from mission_control.adapters.postgres.postgres_secret_store import PostgresSecretStore
from mission_control.adapters.postgres.scope import AsyncpgLoginPool
from mission_control.adapters.sandbox.exit.exit_authority import check_authority, make_confdir
from mission_control.adapters.sandbox.exit.exit_proxy import (
    ExitAddon,
    ExitSettings,
    serve_exit,
)
from mission_control.adapters.secret_store.value_cipher import ValueCipher
from mission_control.application.edge.edge_codes import edge_refusal
from mission_control.application.people.secrets_module import SecretsModule
from mission_control.bootstrap.process_settings import BINDS, ProcessSettings
from mission_control.bootstrap.serving import (
    RefusedToStart,
    make_startup_checks,
    run_entry_point,
    run_process,
    split_bind,
    write_refusals,
)
from mission_control.domain.sandbox.exit_rules import parse_fixture_hosts
from mission_control.domain.sandbox.sandbox_rules import EXIT_CACHE_SECONDS
from mission_control.domain.surface.edge_types import ProcessName, Refusal
from mission_control.interfaces.http.health import Health, make_app

PROCESS: ProcessName = "exit"
DEFAULT_BIND = "0.0.0.0:8080"
DEFAULT_HEALTH_BIND = "127.0.0.1:8081"
FIXTURE_SETTINGS = ("MC_EXIT_FIXTURE_HOSTS", "MC_EXIT_FIXTURE_AUTHORITY_FILE")


def own_hosts_of(settings: ProcessSettings) -> tuple[str, ...]:
    text = settings.values.get("MC_OWN_HOSTS", "")
    return tuple(p.strip().lower() for p in text.split(",") if p.strip())


def production_refusals(settings: ProcessSettings) -> tuple[Refusal, ...]:
    """Rules 3 and 8: what refuses a production start."""
    if not settings.production:
        return ()
    found: list[Refusal] = []
    if not own_hosts_of(settings):
        found.append(
            edge_refusal(
                "REQUEST_INVALID",
                PROCESS,
                reason="missing_field",
                why_key="setting_missing",
                setting="MC_OWN_HOSTS",
            )
        )
    for name in FIXTURE_SETTINGS:
        if settings.values.get(name):
            found.append(
                edge_refusal(
                    "REQUEST_INVALID",
                    PROCESS,
                    reason="wrong_type",
                    why_key="setting_wrong_type",
                    setting=name,
                    expected="absent where MC_PRODUCTION is true",
                )
            )
    return tuple(found)


def upstream_bundle(settings: ProcessSettings, folder: Path) -> Path:
    """The public authorities, and outside production the fixture authority, as one PEM file."""
    bundle = folder / "upstream.pem"
    data = Path(certifi.where()).read_bytes()
    fixture = settings.values.get("MC_EXIT_FIXTURE_AUTHORITY_FILE")
    if fixture and not settings.production:
        data += b"\n" + Path(fixture).read_bytes()
    bundle.write_bytes(data)
    return bundle


async def serve(settings: ProcessSettings) -> int:
    refusals = production_refusals(settings)
    if refusals:
        write_refusals(refusals)
        return 1
    authority = settings.path("MC_EXIT_AUTHORITY_FILE")
    try:
        check_authority(authority)
    except (OSError, ValueError) as error:
        raise RefusedToStart.unreadable_file(PROCESS, authority, error) from error
    key_file = settings.path("MC_SECRETS_KEY_FILE")
    cipher = ValueCipher(key_file)
    fixtures = (
        ()
        if settings.production
        else parse_fixture_hosts(settings.values.get("MC_EXIT_FIXTURE_HOSTS", ""))
    )
    cache = int(settings.values.get("MC_EXIT_CACHE_SECONDS", str(EXIT_CACHE_SECONDS)))
    pool = AsyncpgLoginPool("mc_exit", settings.login_url("mc_exit"))
    store = PostgresExit(pool, SecretsModule(PostgresSecretStore(pool), cipher))
    addon = ExitAddon(
        store,
        ExitSettings(own_hosts=own_hosts_of(settings), fixtures=fixtures, cache_seconds=cache),
    )
    work = Path(tempfile.mkdtemp(prefix="mc-exit-"))  # made 0700 by mkdtemp
    confdir = make_confdir(authority, work / "conf")
    bundle = upstream_bundle(settings, work)
    bind = split_bind(settings.values.get("MC_EXIT_BIND", DEFAULT_BIND))
    health = Health()

    async def proxy() -> None:
        await serve_exit(addon, bind, str(confdir), str(bundle))

    try:
        startup = make_startup_checks(PROCESS, (pool,))
        health_bind = settings.values.get(BINDS[PROCESS], DEFAULT_HEALTH_BIND)
        return await run_process(PROCESS, make_app(health), health_bind, health, startup, proxy)
    finally:
        await pool.close()


def main() -> int:
    return run_entry_point(PROCESS, serve)


if __name__ == "__main__":
    sys.exit(main())
