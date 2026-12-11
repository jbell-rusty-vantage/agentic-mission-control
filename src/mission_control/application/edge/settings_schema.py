"""The process settings table and the readers of installation defaults."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

from mission_control.domain.surface.edge_types import ProcessName

# Who reads a table of settings: one of the four processes, or the installer.
Reader = ProcessName | Literal["install"]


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


def issuer_of(environment: Mapping[str, str]) -> str:
    """`MC_ISSUER`, or `mc:<installation>` when it is absent (01, 7.8)."""
    return environment.get("MC_ISSUER") or f"mc:{environment['MC_INSTALLATION']}"


def is_production(environment: Mapping[str, str]) -> bool:
    """`MC_PRODUCTION`: `true` marks the installation for production; absent is false (SD-164)."""
    return environment.get("MC_PRODUCTION") == "true"
