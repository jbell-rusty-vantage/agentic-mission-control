"""The settings of a process and of the installer (01, 5.9 and 7.8): `MC_` variables, no alias.

`./dev up` writes them locally into `deployments/local/.generated/local.env`; deployed, the
deployment's environment holds them. Which settings each reader reads, and the form of each, are
`READS` and `FORMS` of `application/edge/settings_schema.py`. `startup.settings_refusals` validates
them before use: `read_settings` keeps what `READS` names for the reader, and
its getters give only those, so one table says which settings a process reads. Nothing here reads
the environment at import.

Today's `Settings`, with its settings of other prefixes, stays in `bootstrap/settings.py` for the
files of the waiting list that read it; no process of 01 imports it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit

from mission_control.adapters.local.provider_proxy import ProviderProxy
from mission_control.application.edge.settings_schema import (
    READS,
    Reader,
    is_production,
    issuer_of,
    login_setting,
)
from mission_control.domain.surface.edge_types import ProcessName

# Where each process answers its health check, and the API and Signal ingress listen (7.8).
BINDS: Mapping[ProcessName, str] = {
    "api": "MC_API_BIND",
    "scheduler": "MC_SCHEDULER_HEALTH_BIND",
    "work": "MC_WORK_HEALTH_BIND",
    "ingress": "MC_INGRESS_BIND",
    "exit": "MC_EXIT_HEALTH_BIND",
}


@dataclass(frozen=True)
class ProcessSettings:
    """The settings one reader reads (`READS[reader]`), as step 0 passed them. A getter for a
    setting the reader does not read raises `KeyError`: a defect of the entry point, not of the
    environment."""

    reader: Reader
    values: Mapping[str, str]
    provider_proxy: ProviderProxy | None = None

    def text(self, name: str) -> str:
        return self.values[name]

    def path(self, name: str) -> Path:
        return Path(self.values[name])

    def login_url(self, login: str) -> str:
        return self.values[login_setting(login)]

    def login_password(self, login: str) -> str:
        return unquote(urlsplit(self.login_url(login)).password or "")

    @property
    def installation(self) -> str:
        return self.values["MC_INSTALLATION"]

    @property
    def issuer(self) -> str:
        """`MC_ISSUER`, or `mc:<installation>` when it is absent."""
        return issuer_of(self.values)

    @property
    def production(self) -> bool:
        return is_production(self.values)


def read_settings(reader: Reader, environment: Mapping[str, str]) -> ProcessSettings:
    """The settings `reader` reads, once `settings_refusals(reader, environment)` is empty."""
    names = READS[reader]
    values = {name: environment[name] for name in names if environment.get(name)}
    proxy = (
        ProviderProxy.from_environment(environment)
        if values.get("MC_EGRESS_PROXY") == "env"
        else None
    )
    return ProcessSettings(reader=reader, values=values, provider_proxy=proxy)
