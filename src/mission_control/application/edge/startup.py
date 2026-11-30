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
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal, Protocol
from urllib.parse import urlsplit

from mission_control.application.edge.edge_codes import edge_refusal
from mission_control.application.edge.request_parse import mint_request_id
from mission_control.application.ports.faults import StoreUnavailable
from mission_control.domain.surface.edge_types import (
    DispatchResult,
    ProcessName,
    Refusal,
    RegistrySnapshot,
)
from mission_control.domain.surface.surface_generator import envelope

StartupCheck = Callable[[], Awaitable[Refusal | None]]
# Who reads a table of settings: one of the four processes, or the installer.
Reader = ProcessName | Literal["install"]


@dataclass(frozen=True)
class NamedCheck:
    name: str
    check: StartupCheck


class LoginPool(Protocol):
    """What step 1 needs of a pool: its login's name. The pool itself is an adapter's."""

    login: str


# The logins of each process, in this order (01, 7.8; R-01-7, R-01-17).
PROCESS_LOGINS: Mapping[ProcessName, tuple[str, ...]] = {
    "api": ("mc_api",),
    "scheduler": ("mc_decider", "mc_dispatcher", "mc_views", "mc_drainer"),
    "work": ("mc_unit",),
    "ingress": ("mc_ingress",),
}
# The seven logins, in the order of the table above (R-01-16).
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
    "MC_API_URL": HTTP_FORM,
    "MC_ISSUER": TEXT_FORM,
    "MC_ISSUER_JWKS": PATH_FORM,
    "MC_ISSUER_KEY_FILE": PATH_FORM,
    "MC_INSTALLATION_FILE": PATH_FORM,
    "MC_PRODUCTION": SettingForm(lambda v: v in ("true", "false"), "`true` or `false`"),
    "MC_OBJECT_STORAGE_URL": HTTP_FORM,
    "MC_OBJECT_STORAGE_REGION": TEXT_FORM,
    "MC_OBJECT_STORAGE_BUCKET": SettingForm(lambda v: bool(BUCKET.match(v)), "a bucket's name"),
    "MC_OBJECT_STORAGE_ACCESS_KEY_FILE": PATH_FORM,
}
# The two settings that may be absent (A8, step 0): `MC_ISSUER` is then `mc:<installation>`, and
# `MC_PRODUCTION` false.
MAY_BE_ABSENT = frozenset({"MC_ISSUER", "MC_PRODUCTION"})
OBJECT_STORAGE = (
    "MC_OBJECT_STORAGE_URL",
    "MC_OBJECT_STORAGE_REGION",
    "MC_OBJECT_STORAGE_BUCKET",
    "MC_OBJECT_STORAGE_ACCESS_KEY_FILE",
)
TEMPORAL = ("MC_TEMPORAL_ADDRESS", "MC_TEMPORAL_NAMESPACE")

# The settings each reads at build step 1 (01, 7.8; 5.9's column "Read by").
READS: Mapping[Reader, tuple[str, ...]] = {
    "api": (
        "MC_INSTALLATION",
        login_setting("mc_api"),
        *TEMPORAL,
        "MC_API_BIND",
        "MC_ISSUER",
        "MC_ISSUER_JWKS",
        "MC_INSTALLATION_FILE",
        "MC_PRODUCTION",
        *OBJECT_STORAGE,
    ),
    "scheduler": (
        "MC_INSTALLATION",
        *(login_setting(login) for login in PROCESS_LOGINS["scheduler"]),
        *TEMPORAL,
        "MC_SCHEDULER_HEALTH_BIND",
        "MC_PRODUCTION",
    ),
    "work": (
        "MC_INSTALLATION",
        login_setting("mc_unit"),
        *TEMPORAL,
        "MC_WORK_HEALTH_BIND",
        "MC_PRODUCTION",
        *OBJECT_STORAGE,
    ),
    "ingress": (
        "MC_INSTALLATION",
        login_setting("mc_ingress"),
        "MC_INGRESS_BIND",
        "MC_PRODUCTION",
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
                why = f"The setting `{name}` is not set."
                refusals.append(
                    edge_refusal("REQUEST_INVALID", reader, reason="missing_field", why=why)
                )
            continue
        form = FORMS[name]
        if not form.holds(value):
            why = f"The setting `{name}` is not {form.words}."
            refusals.append(edge_refusal("REQUEST_INVALID", reader, reason="wrong_type", why=why))
    return tuple(refusals)


def refusal_line(refusals: tuple[Refusal, ...]) -> str:
    """The envelope of start-up refusals, with a fresh request id, as one line of JSON (A8)."""
    result = DispatchResult(request_id=mint_request_id(), reply=None, refusals=refusals)
    return json.dumps(envelope(result), ensure_ascii=False, separators=(",", ":"))


def issuer_of(environment: Mapping[str, str]) -> str:
    """`MC_ISSUER`, or `mc:<installation>` when it is absent (01, 7.8)."""
    return environment.get("MC_ISSUER") or f"mc:{environment['MC_INSTALLATION']}"


def is_production(environment: Mapping[str, str]) -> bool:
    """`MC_PRODUCTION`: `true` marks the installation for production; absent is false (SD-164)."""
    return environment.get("MC_PRODUCTION") == "true"


# ----------------------------------------------------------------------- the contract range


def parse_version(text: str) -> tuple[int, int, int] | None:
    parts = text.split(".")
    if len(parts) != 3 or not all(p.isascii() and p.isdigit() for p in parts):
        return None
    return int(parts[0]), int(parts[1]), int(parts[2])


def write_version(version: tuple[int, int, int]) -> str:
    return ".".join(str(n) for n in version)


def contract_range_refusal(
    value: str, what: str, minimum: tuple[int, int, int], below: tuple[int, int, int]
) -> Refusal | None:
    """Step 2 (A8): the contract version is inside `minimum <= v < below`, as integer triples.
    Pure. `what` names the process."""
    version = parse_version(value)
    if version is not None and minimum <= version < below:
        return None
    why = (
        f"The database is at contract version `{value}`; this release serves"
        f" `{write_version(minimum)}` up to, not including, `{write_version(below)}`."
    )
    return edge_refusal("CONTRACT_VERSION_UNSERVED", what, why=why)


def snapshot_refusal(own: RegistrySnapshot, shipped: RegistrySnapshot | None) -> Refusal | None:
    """A2: None at the release `dev`, where nothing is shipped; a refusal `INTERNAL_ERROR` when the
    snapshot the API made differs from the one its release shipped. Pure."""
    if shipped is None:
        return None
    if own.release == shipped.release and own.registry_hash == shipped.registry_hash:
        return None
    why = (
        f"The registry of release `{own.release}` ({own.registry_hash}) differs from the snapshot"
        f" it shipped, release `{shipped.release}` ({shipped.registry_hash})."
    )
    return edge_refusal("INTERNAL_ERROR", "api", why=why)


# --------------------------------------------------------------------------- the checks


async def startup_checks(
    process: ProcessName,
    pools: tuple[LoginPool, ...],
    checks: tuple[NamedCheck, ...],
    *,
    environment: Mapping[str, str],
    read_version: Callable[[Any], Awaitable[Any]],
    minimum: tuple[int, int, int],
    below: tuple[int, int, int],
) -> tuple[Refusal, ...]:
    """A8. `pools` are the process's, one for each login of `PROCESS_LOGINS[process]` in its
    order; `read_version` is the wrapper of `contract_version()`, which the entry point gives so
    that this module imports no adapter."""
    refusals = list(settings_refusals(process, environment))
    if refusals:
        return tuple(refusals)
    value: str | None = None
    for pool in pools:
        try:
            value = str(await read_version(pool))
        except StoreUnavailable:
            why = f"The login `{pool.login}` could not reach the database."
            refusals.append(edge_refusal("STORE_UNAVAILABLE", process, reason="database", why=why))
            value = None
            break
    if value is not None:
        refused = contract_range_refusal(value, process, minimum, below)
        if refused is not None:
            refusals.append(refused)
    for named in checks:
        refused = await named.check()
        if refused is not None:
            refusals.append(refused)
    return tuple(refusals)
