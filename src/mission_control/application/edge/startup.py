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
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from mission_control.application.edge.edge_codes import edge_refusal
from mission_control.application.edge.operation_dispatcher import fault_refusal
from mission_control.application.edge.request_parse import mint_request_id
from mission_control.application.edge.settings_schema import FORMS, MAY_BE_ABSENT, READS, Reader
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


@dataclass(frozen=True)
class NamedCheck:
    name: str
    check: StartupCheck
    requires_prior_success: bool = False


class NamedLogin(Protocol):
    """What step 1 needs of a pool: its login's name. The pool itself is 7.7's, an adapter's."""

    login: str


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
