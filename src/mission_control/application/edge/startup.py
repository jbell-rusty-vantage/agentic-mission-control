"""The start-up checks of the four processes, and the settings each reads (01, 7.8 and A8).

A process runs its start-up checks before it serves and refuses to start when one fails (R-01-11):

0. every setting it reads is set and well formed (`settings_refusals`, pure);
1. the database answers `contract_version()` for each of its logins, in the order of
   `PROCESS_LOGINS`, stopping at the first that fails;
2. the version is inside the range this release serves (`contract_range_refusal`, pure), skipped
   when step 1 gave none;
3. each check its entry point writes, in order.

A start-up check is a line of an entry point; nothing registers one at run time. `snapshot_refusal`
compares, in a cut release, the snapshot the API made with the one it shipped (A2). Temporal is not
checked: the API serves without it, and a worker process waits for it.

Each refusal here is one of the edge's, whose `what` begins with the process's name (or `install`
for the installer, which reads its settings through the same table).
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal, Protocol
from urllib.parse import urlsplit

from mission_control.application.edge.edge_codes import edge_refusal
from mission_control.application.edge.operation_dispatcher import fault_refusal
from mission_control.application.edge.request_parse import mint_request_id
from mission_control.application.ports.faults import StoreUnavailable
from mission_control.domain.surface.edge_types import (
    DispatchResult,
    ProcessName,
    Refusal,
    RegistrySnapshot,
)
from mission_control.domain.surface.operation_registry import version_text, version_triple
from mission_control.domain.surface.surface_generator import envelope

# The log of the start-up checks and of a process refused before it serves.
STARTUP_LOG = logging.getLogger("mission_control.startup")

StartupCheck = Callable[[], Awaitable[Refusal | None]]
# Who reads a table of settings: one of the four processes, or the installer.
Reader = ProcessName | Literal["install"]


@dataclass(frozen=True)
class NamedCheck:
    name: str
    check: StartupCheck
    requires_prior_success: bool = False


class NamedLogin(Protocol):
    """What step 1 needs of a pool: its login's name. The pool itself is 7.7's, an adapter's."""

    login: str


# The logins of each process, in this order (01, 7.8; R-01-7, R-01-17).
PROCESS_LOGINS: Mapping[ProcessName, tuple[str, ...]] = {
    "api": ("mc_api",),
    "scheduler": ("mc_decider", "mc_dispatcher", "mc_views", "mc_drainer"),
    "work": ("mc_unit",),
    "ingress": ("mc_ingress",),
    "exit": ("mc_exit",),  # 10, 7.8: the fifth process
}
# The eight logins, in the order of the table above (R-01-16).
LOGINS: tuple[str, ...] = tuple(login for logins in PROCESS_LOGINS.values() for login in logins)


def login_setting(login: str) -> str:
    """`MC_DATABASE_URL_<LOGIN>`: the login's name in upper case without `mc_` (01, 7.8)."""
    return f"MC_DATABASE_URL_{login.removeprefix('mc_').upper()}"


# ----------------------------------------------------------------------------- the settings

INSTALLATION = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
NAMESPACE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,254}$")
BUCKET = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")


def _is_host_and_port(value: str) -> bool:
    host, colon, port = value.rpartition(":")
    return bool(colon and host and port.isascii() and port.isdigit() and 0 < int(port) < 65536)


def _is_database_url(value: str) -> bool:
    parts = urlsplit(value)
    return parts.scheme in ("postgresql", "postgres") and bool(parts.hostname and parts.username)


def _is_http_url(value: str) -> bool:
    parts = urlsplit(value)
    return parts.scheme in ("http", "https") and bool(parts.hostname)


@dataclass(frozen=True)
class SettingForm:
    """What a setting must be, and the words that say it in a refusal's `why`."""

    holds: Callable[[str], bool]
    words: str


INSTALLATION_FORM = SettingForm(
    lambda v: bool(INSTALLATION.match(v)),
    "1 to 32 lower-case letters, digits and `-`, a letter first",
)
URL_FORM = SettingForm(_is_database_url, "a `postgresql://` address with a login")
BIND_FORM = SettingForm(_is_host_and_port, "a host and a port, `<host>:<port>`")
HTTP_FORM = SettingForm(_is_http_url, "an `http://` or `https://` address")
PATH_FORM = SettingForm(lambda v: bool(v.strip()), "a path")
TEXT_FORM = SettingForm(lambda v: bool(v.strip()), "a name")

# Every setting of 01's 7.8 that build step 1 reads, with the object storage settings of 07 that
# the object storage check reads, and its form.
FORMS: Mapping[str, SettingForm] = {
    "MC_INSTALLATION": INSTALLATION_FORM,
    **{login_setting(login): URL_FORM for login in LOGINS},
    "MC_DATABASE_URL_ADMIN": URL_FORM,
    "MC_TEMPORAL_ADDRESS": BIND_FORM,
    "MC_TEMPORAL_NAMESPACE": SettingForm(
        lambda v: bool(NAMESPACE.match(v)), "a Temporal namespace's name"
    ),
    "MC_API_BIND": BIND_FORM,
    "MC_INGRESS_BIND": BIND_FORM,
    "MC_SCHEDULER_HEALTH_BIND": BIND_FORM,
    "MC_WORK_HEALTH_BIND": BIND_FORM,
    "MC_AGENT_SLOTS": SettingForm(
        lambda v: v.isascii() and v.isdigit() and bool(v.strip("0")), "a positive integer"
    ),
    "MC_HOLD_DIR": PATH_FORM,
    "MC_API_URL": HTTP_FORM,
    "MC_PAGES_ORIGIN": HTTP_FORM,
    "MC_PAGE_KEY_FILE": PATH_FORM,
    "MC_ISSUER": TEXT_FORM,
    "MC_ISSUER_JWKS": PATH_FORM,
    "MC_ISSUER_KEY_FILE": PATH_FORM,
    "MC_INSTALLATION_FILE": PATH_FORM,
    "MC_PRODUCTION": SettingForm(lambda v: v in ("true", "false"), "`true` or `false`"),
    "MC_OBJECT_STORAGE_URL": HTTP_FORM,
    "MC_SEED_DIR": PATH_FORM,
    "MC_KNOWLEDGE_BINDING_FILE": PATH_FORM,
    "MC_EXPORT_BINDINGS_FILE": PATH_FORM,
    "MC_NOTEBOOK_BINDING_FILE": PATH_FORM,
    "MC_PROVIDER_TABLE_DIR": PATH_FORM,
    "MC_OBJECT_STORAGE_REGION": TEXT_FORM,
    "MC_OBJECT_STORAGE_BUCKET": SettingForm(lambda v: bool(BUCKET.match(v)), "a bucket's name"),
    "MC_OBJECT_STORAGE_ACCESS_KEY_FILE": PATH_FORM,
    "MC_SANDBOX_PROVIDER": SettingForm(
        lambda v: bool(re.fullmatch(r"[a-z][a-z0-9_]{0,31}", v)), "a sandbox provider's key"
    ),
    "MC_SANDBOX_DOCKER_HOST": TEXT_FORM,
    # The exit's (10, 7.8).
    "MC_EXIT_BIND": BIND_FORM,
    "MC_EXIT_HEALTH_BIND": BIND_FORM,
    "MC_EXIT_AUTHORITY_FILE": PATH_FORM,
    "MC_SECRETS_KEY_FILE": PATH_FORM,
    "MC_OWN_HOSTS": SettingForm(
        lambda v: all(bool(p.strip()) for p in v.split(",")), "host patterns joined by `,`"
    ),
    "MC_EXIT_CACHE_SECONDS": SettingForm(
        lambda v: v.isascii() and v.isdigit() and 0 <= int(v) <= 60, "an integer from 0 to 60"
    ),
    "MC_EXIT_FIXTURE_HOSTS": SettingForm(
        lambda v: all("=" in p for p in v.split(",") if p.strip()),
        "`<host>=<address>` pairs joined by `,`",
    ),
    "MC_EXIT_FIXTURE_AUTHORITY_FILE": PATH_FORM,
    "MC_SANDBOX_SUBNETS": TEXT_FORM,
    "MC_SANDBOX_EXIT_CONTAINER": TEXT_FORM,
    "MC_SANDBOX_EXIT_URL": HTTP_FORM,
    "MC_EXIT_AUTHORITY_CERT_FILE": PATH_FORM,
    "MC_LANGSMITH_ENDPOINT": HTTP_FORM,
}
# The two settings that may be absent (A8, step 0): `MC_ISSUER` is then `mc:<installation>`, and
# `MC_PRODUCTION` false.
MAY_BE_ABSENT = frozenset(
    {
        "MC_ISSUER",
        "MC_PRODUCTION",
        "MC_SEED_DIR",
        "MC_HOLD_DIR",
        "MC_KNOWLEDGE_BINDING_FILE",
        "MC_EXPORT_BINDINGS_FILE",
        "MC_NOTEBOOK_BINDING_FILE",
        "MC_PAGES_ORIGIN",
        "MC_PAGE_KEY_FILE",
        "MC_SANDBOX_PROVIDER",
        "MC_SANDBOX_DOCKER_HOST",
        "MC_EXIT_BIND",
        "MC_EXIT_HEALTH_BIND",
        "MC_OWN_HOSTS",
        "MC_EXIT_CACHE_SECONDS",
        "MC_EXIT_FIXTURE_HOSTS",
        "MC_EXIT_FIXTURE_AUTHORITY_FILE",
        "MC_SANDBOX_SUBNETS",
        "MC_SANDBOX_EXIT_CONTAINER",
        "MC_SANDBOX_EXIT_URL",
        "MC_EXIT_AUTHORITY_CERT_FILE",
        "MC_SECRETS_KEY_FILE",
        "MC_LANGSMITH_ENDPOINT",
    }
)
OBJECT_STORAGE = (
    "MC_OBJECT_STORAGE_URL",
    "MC_OBJECT_STORAGE_REGION",
    "MC_OBJECT_STORAGE_BUCKET",
    "MC_OBJECT_STORAGE_ACCESS_KEY_FILE",
)
TEMPORAL = ("MC_TEMPORAL_ADDRESS", "MC_TEMPORAL_NAMESPACE")
# The work process's settings of a networked sandbox and of LangSmith's (10, 7.7 to 7.9).
SANDBOX_EXIT = (
    "MC_SANDBOX_SUBNETS",
    "MC_SANDBOX_EXIT_CONTAINER",
    "MC_SANDBOX_EXIT_URL",
    "MC_EXIT_AUTHORITY_CERT_FILE",
    "MC_EXIT_FIXTURE_AUTHORITY_FILE",
    "MC_LANGSMITH_ENDPOINT",
)

# The settings each reads at build step 1 (01, 7.8; 5.9's column "Read by").
READS: Mapping[Reader, tuple[str, ...]] = {
    "api": (
        "MC_INSTALLATION",
        login_setting("mc_api"),
        *TEMPORAL,
        "MC_API_BIND",
        "MC_API_URL",
        "MC_PAGES_ORIGIN",
        "MC_PAGE_KEY_FILE",
        "MC_NOTEBOOK_BINDING_FILE",
        "MC_EXPORT_BINDINGS_FILE",
        "MC_SEED_DIR",
        "MC_PROVIDER_TABLE_DIR",
        "MC_ISSUER",
        "MC_ISSUER_JWKS",
        "MC_INSTALLATION_FILE",
        "MC_PRODUCTION",
        "MC_SECRETS_KEY_FILE",
        "MC_OWN_HOSTS",
        "MC_SANDBOX_PROVIDER",
        *OBJECT_STORAGE,
    ),
    "scheduler": (
        "MC_INSTALLATION",
        *(login_setting(login) for login in PROCESS_LOGINS["scheduler"]),
        *TEMPORAL,
        *OBJECT_STORAGE,
        "MC_SCHEDULER_HEALTH_BIND",
        "MC_PRODUCTION",
    ),
    "work": (
        "MC_INSTALLATION",
        login_setting("mc_unit"),
        *TEMPORAL,
        "MC_WORK_HEALTH_BIND",
        "MC_AGENT_SLOTS",
        "MC_SECRETS_KEY_FILE",
        "MC_OWN_HOSTS",
        "MC_KNOWLEDGE_BINDING_FILE",
        "MC_EXPORT_BINDINGS_FILE",
        "MC_NOTEBOOK_BINDING_FILE",
        "MC_HOLD_DIR",
        "MC_PROVIDER_TABLE_DIR",
        "MC_PRODUCTION",
        "MC_SANDBOX_PROVIDER",
        "MC_SANDBOX_DOCKER_HOST",
        *SANDBOX_EXIT,
        *OBJECT_STORAGE,
    ),
    "ingress": (
        "MC_INSTALLATION",
        login_setting("mc_ingress"),
        "MC_INGRESS_BIND",
        "MC_PRODUCTION",
    ),
    "exit": (
        "MC_INSTALLATION",
        login_setting("mc_exit"),
        "MC_EXIT_BIND",
        "MC_EXIT_HEALTH_BIND",
        "MC_EXIT_AUTHORITY_FILE",
        "MC_SECRETS_KEY_FILE",
        "MC_OWN_HOSTS",
        "MC_PRODUCTION",
        "MC_EXIT_CACHE_SECONDS",
        "MC_EXIT_FIXTURE_HOSTS",
        "MC_EXIT_FIXTURE_AUTHORITY_FILE",
    ),
    "install": (
        "MC_INSTALLATION",
        *(login_setting(login) for login in LOGINS),
        "MC_DATABASE_URL_ADMIN",
        "MC_API_URL",
        "MC_ISSUER",
        "MC_ISSUER_JWKS",
        "MC_ISSUER_KEY_FILE",
        "MC_INSTALLATION_FILE",
    ),
}


def settings_refusals(reader: Reader, environment: Mapping[str, str]) -> tuple[Refusal, ...]:
    """Step 0 (A8): every setting `reader` reads is set and well formed. Pure."""
    refusals = []
    for name in READS[reader]:
        value = environment.get(name)
        if value is None or value == "":
            if name not in MAY_BE_ABSENT:
                refusal = edge_refusal(
                    "REQUEST_INVALID",
                    reader,
                    reason="missing_field",
                    why_key="setting_missing",
                    setting=name,
                )
                refusals.append(refusal)
            continue
        form = FORMS[name]
        if not form.holds(value):
            refusal = edge_refusal(
                "REQUEST_INVALID",
                reader,
                reason="wrong_type",
                why_key="setting_wrong_type",
                setting=name,
                expected=form.words,
            )
            refusals.append(refusal)
    return tuple(refusals)


def refusal_line(refusals: tuple[Refusal, ...], request_id: str | None = None) -> str:
    """The envelope of start-up refusals as one line of JSON (A8), under the request id the start
    minted and logged its faults with, or a fresh one."""
    given = request_id if request_id is not None else mint_request_id()
    result = DispatchResult(request_id=given, reply=None, refusals=refusals)
    return json.dumps(envelope(result), ensure_ascii=False, separators=(",", ":"))


def issuer_of(environment: Mapping[str, str]) -> str:
    """`MC_ISSUER`, or `mc:<installation>` when it is absent (01, 7.8)."""
    return environment.get("MC_ISSUER") or f"mc:{environment['MC_INSTALLATION']}"


def is_production(environment: Mapping[str, str]) -> bool:
    """`MC_PRODUCTION`: `true` marks the installation for production; absent is false (SD-164)."""
    return environment.get("MC_PRODUCTION") == "true"


# ----------------------------------------------------------------------- the contract range


def contract_range_refusal(
    value: str, what: str, minimum: tuple[int, int, int], below: tuple[int, int, int]
) -> Refusal | None:
    """Step 2 (A8): the contract version is inside `minimum <= v < below`, as integer triples.
    Pure. `what` names the process."""
    version = version_triple(value)
    if version is not None and minimum <= version < below:
        return None
    return edge_refusal(
        "CONTRACT_VERSION_UNSERVED",
        what,
        version=value,
        min=version_text(minimum),
        below=version_text(below),
    )


def snapshot_refusal(own: RegistrySnapshot, shipped: RegistrySnapshot | None) -> Refusal | None:
    """A2: None at the release `dev`, where nothing is shipped; a refusal `INTERNAL_ERROR` when the
    snapshot the API made differs from the one its release shipped. Pure."""
    if shipped is None:
        return None
    if own.release == shipped.release and own.registry_hash == shipped.registry_hash:
        return None
    return edge_refusal(
        "INTERNAL_ERROR",
        "api",
        why_key="shipped_snapshot_differs",
        release=own.release,
        hash=own.registry_hash,
        shipped_release=shipped.release,
        shipped_hash=shipped.registry_hash,
    )


# --------------------------------------------------------------------------- the checks


async def startup_checks(
    process: ProcessName,
    pools: tuple[NamedLogin, ...],
    checks: tuple[NamedCheck, ...],
    *,
    read_version: Callable[[Any], Awaitable[Any]],
    minimum: tuple[int, int, int],
    below: tuple[int, int, int],
    request_id: str,
) -> tuple[Refusal, ...]:
    """A8's steps 1 to 3. Step 0, `settings_refusals`, runs before them, when the process starts
    and before anything is built from its settings (`bootstrap/serving.py`). `pools` are the
    process's, one for each login of `PROCESS_LOGINS[process]` in its order; `read_version` is the
    wrapper of `contract_version()`, which the entry point gives so that this module imports no
    adapter. `request_id` is the start-up's, minted before the checks: a fault is logged with it,
    and the refusals are printed under it."""
    refusals: list[Refusal] = []
    value: str | None = None
    for pool in pools:
        try:
            raw = await read_version(pool)
        except StoreUnavailable:
            refusal = edge_refusal(
                "STORE_UNAVAILABLE",
                process,
                reason="database",
                why_key="login_unreachable",
                login=pool.login,
            )
            refusals.append(refusal)
            value = None
            break
        except Exception as error:  # any other fault of the database (A7: it rises): a defect
            refusals.append(fault_refusal(request_id, process, error))
            value = None
            break
        if raw is None:  # a contract_version() of NULL: a defect of the database
            null = ValueError(f"contract_version() gave NULL to the login {pool.login}")
            refusals.append(fault_refusal(request_id, process, null))
            value = None
            break
        value = str(raw)
    if value is not None:
        refused = contract_range_refusal(value, process, minimum, below)
        if refused is not None:
            refusals.append(refused)
    for named in checks:
        if refusals and named.requires_prior_success:
            continue
        refused = await named.check()
        if refused is not None:
            refusals.append(refused)
    return tuple(refusals)


def object_storage_check(
    process: ProcessName, reachable: Callable[[], Awaitable[bool]], bucket: str, url: str
) -> NamedCheck:
    """The object storage check of the API's and the work process's entry points (7.8): this
    specification's at build step 1, over the plain reachability call; 07's Blob custody's from
    step 2. A bucket that does not answer is `STORE_UNAVAILABLE`, reason `object_storage`."""

    async def check() -> Refusal | None:
        if await reachable():
            return None
        return edge_refusal(
            "STORE_UNAVAILABLE",
            process,
            reason="object_storage",
            why_key="custody_unreachable",
            bucket=bucket,
            url=url,
        )

    return NamedCheck("object_storage", check)
