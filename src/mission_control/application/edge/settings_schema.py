"""Define every setting the five processes and the installer read.

Each setting has a form, a set of readers and a rule for whether it may be absent.
Startup uses this table to validate the environment. ProcessSettings uses it to read
the validated values and their installation defaults.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

from mission_control.domain.surface.edge_types import ProcessName

# Settings are validated for each process and for the installer separately.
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
    """Return the database URL setting for the named login."""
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
    """A setting predicate and its description in a validation refusal."""

    holds: Callable[[str], bool]
    words: str


INSTALLATION_FORM = SettingForm(
    lambda value: bool(INSTALLATION.match(value)),
    "1 to 32 lower-case letters, digits and `-`, a letter first",
)
URL_FORM = SettingForm(_is_database_url, "a `postgresql://` address with a login")
BIND_FORM = SettingForm(_is_host_and_port, "a host and a port, `<host>:<port>`")
HTTP_FORM = SettingForm(_is_http_url, "an `http://` or `https://` address")
PATH_FORM = SettingForm(lambda value: bool(value.strip()), "a path")
TEXT_FORM = SettingForm(lambda value: bool(value.strip()), "a name")

# Every setting of 01's 7.8 that build step 1 reads, with the object storage settings of 07 that
# the object storage check reads, and its form.
FORMS: Mapping[str, SettingForm] = {
    "MC_INSTALLATION": INSTALLATION_FORM,
    **{login_setting(login): URL_FORM for login in LOGINS},
    "MC_DATABASE_URL_ADMIN": URL_FORM,
    "MC_TEMPORAL_ADDRESS": BIND_FORM,
    "MC_TEMPORAL_NAMESPACE": SettingForm(
        lambda value: bool(NAMESPACE.match(value)), "a Temporal namespace's name"
    ),
    "MC_API_BIND": BIND_FORM,
    "MC_INGRESS_BIND": BIND_FORM,
    "MC_SCHEDULER_HEALTH_BIND": BIND_FORM,
    "MC_WORK_HEALTH_BIND": BIND_FORM,
    "MC_AGENT_SLOTS": SettingForm(
        lambda value: value.isascii() and value.isdigit() and bool(value.strip("0")),
        "a positive integer",
    ),
    "MC_HOLD_DIR": PATH_FORM,
    "MC_API_URL": HTTP_FORM,
    "MC_PAGES_ORIGIN": HTTP_FORM,
    "MC_PAGE_KEY_FILE": PATH_FORM,
    "MC_ISSUER": TEXT_FORM,
    "MC_ISSUER_JWKS": PATH_FORM,
    "MC_ISSUER_KEY_FILE": PATH_FORM,
    "MC_INSTALLATION_FILE": PATH_FORM,
    "MC_PRODUCTION": SettingForm(lambda value: value in ("true", "false"), "`true` or `false`"),
    "MC_EGRESS_PROXY": SettingForm(lambda value: value == "env", "env"),
    "MC_OBJECT_STORAGE_URL": HTTP_FORM,
    "MC_SEED_DIR": PATH_FORM,
    "MC_KNOWLEDGE_BINDING_FILE": PATH_FORM,
    "MC_KNOWLEDGE_WORKFLOW_FILE": PATH_FORM,
    "MC_KNOWLEDGE_WAKE_FILE": PATH_FORM,
    "MC_EXPORT_BINDINGS_FILE": PATH_FORM,
    "MC_EFFECT_TARGETS_FILE": PATH_FORM,
    "MC_NOTEBOOK_BINDING_FILE": PATH_FORM,
    "MC_PROVIDER_TABLE_DIR": PATH_FORM,
    "MC_IMPORT_SOURCES_FILE": PATH_FORM,
    # The database contract checkout a stage's `schema_workspace` is cut from (`workspace/`,
    # `workspace-scopes/`, `scripts/schema-workspace/cli.mjs`); the API's compile and seal read it.
    "MC_SCHEMA_WORKSPACE_DIR": PATH_FORM,
    "MC_OBJECT_STORAGE_REGION": TEXT_FORM,
    "MC_OBJECT_STORAGE_BUCKET": SettingForm(
        lambda value: bool(BUCKET.match(value)), "a bucket's name"
    ),
    "MC_OBJECT_STORAGE_ACCESS_KEY_FILE": PATH_FORM,
    "MC_SANDBOX_PROVIDER": SettingForm(
        lambda value: bool(re.fullmatch(r"[a-z][a-z0-9_]{0,31}", value)), "a sandbox provider's key"
    ),
    "MC_SANDBOX_DOCKER_HOST": TEXT_FORM,
    # The exit's (10, 7.8).
    "MC_EXIT_BIND": BIND_FORM,
    "MC_EXIT_HEALTH_BIND": BIND_FORM,
    "MC_EXIT_AUTHORITY_FILE": PATH_FORM,
    "MC_SECRETS_KEY_FILE": PATH_FORM,
    "MC_OWN_HOSTS": SettingForm(
        lambda value: all(bool(part.strip()) for part in value.split(",")),
        "host patterns joined by `,`",
    ),
    "MC_EXIT_CACHE_SECONDS": SettingForm(
        lambda value: value.isascii() and value.isdigit() and 0 <= int(value) <= 60,
        "an integer from 0 to 60",
    ),
    "MC_EXIT_FIXTURE_HOSTS": SettingForm(
        lambda value: all("=" in part for part in value.split(",") if part.strip()),
        "`<host>=<address>` pairs joined by `,`",
    ),
    "MC_EXIT_FIXTURE_AUTHORITY_FILE": PATH_FORM,
    "MC_SANDBOX_SUBNETS": TEXT_FORM,
    "MC_SANDBOX_EXIT_CONTAINER": TEXT_FORM,
    "MC_SANDBOX_EXIT_URL": HTTP_FORM,
    "MC_EXIT_AUTHORITY_CERT_FILE": PATH_FORM,
    "MC_LANGSMITH_ENDPOINT": HTTP_FORM,
}
# Optional settings use a default or enable a feature only when configured.
MAY_BE_ABSENT = frozenset(
    {
        "MC_EGRESS_PROXY",
        "MC_ISSUER",
        "MC_PRODUCTION",
        "MC_KNOWLEDGE_WAKE_FILE",
        "MC_KNOWLEDGE_WORKFLOW_FILE",
        "MC_SEED_DIR",
        "MC_HOLD_DIR",
        "MC_KNOWLEDGE_BINDING_FILE",
        "MC_EXPORT_BINDINGS_FILE",
        "MC_EFFECT_TARGETS_FILE",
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
        "MC_IMPORT_SOURCES_FILE",
        "MC_SCHEMA_WORKSPACE_DIR",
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
        "MC_EGRESS_PROXY",
        login_setting("mc_api"),
        *TEMPORAL,
        "MC_API_BIND",
        "MC_API_URL",
        "MC_PAGES_ORIGIN",
        "MC_KNOWLEDGE_WORKFLOW_FILE",
        "MC_PAGE_KEY_FILE",
        "MC_NOTEBOOK_BINDING_FILE",
        "MC_EXPORT_BINDINGS_FILE",
        "MC_SEED_DIR",
        "MC_PROVIDER_TABLE_DIR",
        "MC_IMPORT_SOURCES_FILE",
        "MC_SCHEMA_WORKSPACE_DIR",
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
        "MC_KNOWLEDGE_WORKFLOW_FILE",
    ),
    "work": (
        "MC_INSTALLATION",
        "MC_EGRESS_PROXY",
        login_setting("mc_unit"),
        *TEMPORAL,
        "MC_WORK_HEALTH_BIND",
        "MC_AGENT_SLOTS",
        "MC_KNOWLEDGE_WORKFLOW_FILE",
        "MC_SECRETS_KEY_FILE",
        "MC_OWN_HOSTS",
        "MC_KNOWLEDGE_BINDING_FILE",
        "MC_EXPORT_BINDINGS_FILE",
        "MC_EFFECT_TARGETS_FILE",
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
        "MC_KNOWLEDGE_WAKE_FILE",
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
    """Read the configured issuer, defaulting to the installation identity."""
    return environment.get("MC_ISSUER") or f"mc:{environment['MC_INSTALLATION']}"


def is_production(environment: Mapping[str, str]) -> bool:
    """Return whether the environment marks this installation for production."""
    return environment.get("MC_PRODUCTION") == "true"
