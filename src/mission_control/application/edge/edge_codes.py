"""The eleven codes of the edge (01, 7.6; R-01-60; U23), the refusals the edge makes with them
(5.5), the mapping of a fault to its refusal (A5, step 0), and the one JSON log line of the edge.

Their owner in the registry of codes is the Operation dispatcher. No handler returns one: a handler
that does is a defect, turned into `INTERNAL_ERROR`. `EDGE_WIRE` holds their status and exit, which
no other owner states (7.3). At build step 1 the bootstrap makes the snapshot's codes from this file
alone (`edge_code_facts`), one of step 1's stand-ins (01, 2.4), until the compiler's registry of
codes exists at step 2.

Every sentence a refusal of the edge carries is in `WHY`, the start-up's and the installer's among
them: `edge_refusal` takes it by the reason, or by the code, or by a key given as `why_key`.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from types import MappingProxyType

from mission_control.application.ports.faults import ServiceUnavailable, StoreUnavailable
from mission_control.domain.engine.compiler.manifest_types import JsonPointer
from mission_control.domain.surface.edge_catalog import EDGE_CODES as EDGE_CODES
from mission_control.domain.surface.edge_catalog import EDGE_OWNER as EDGE_OWNER
from mission_control.domain.surface.edge_catalog import EDGE_WIRE
from mission_control.domain.surface.edge_types import (
    CodeFacts,
    Hash,
    JsonValue,
    Refusal,
    Remedy,
)
from mission_control.domain.surface.operation_registry import code_facts
from mission_control.domain.surface.registry_json import hash_json

EDGE_LOG = logging.getLogger("mission_control.edge")


# Every `why` of a refusal of the edge (5.5 and 7.6's tables), a word in braces filled in: by code
# where one sentence serves the code, by reason where the reason gives its own, and by a key of its
# own where the start-up, the installer or `missionctl` needs another sentence.
WHY: Mapping[str, str] = MappingProxyType(
    {
        # by code
        "UNAUTHENTICATED": "The credential was missing or was not accepted.",
        "KIND_NOT_ALLOWED": "A principal of kind `{kind}` may not call this operation.",
        "PERSON_ONLY": "Only a person may do this.",
        # by reason: an operation that needs the tenant's owner (a spec's `needs`)
        "not_tenant_owner": "You are signed in, but not as this tenant's owner.",
        # by reason: an operation a person does for themself (a spec's `needs` `self`)
        "not_self": "This is done by a person for themself, with no agent acting for them.",
        # by code: an act a person confirms on its page (a spec's `needs` `fresh_passkey`)
        "CONFIRMATION_REQUIRED": "The act was sent without a passkey confirmation from its page.",
        "unsupported_control": (
            "This action needs control database {minimum} or later in the served range. "
            "The installation reports {version}. Refresh system_status before retrying."
        ),
        "OPERATION_UNKNOWN": "No operation of that name can be called this way.",
        # by reason (2026-12-10: the coordinator sent an act to /v1/reads and was not told which)
        "wrong_mode": (
            "The name is an operation of the other mode: over the API a read is POSTed to "
            "/v1/reads/<name> and an act to /v1/acts/<name>; its reference gives its mode."
        ),
        "not_on_transport": (
            "The operation is not served on this transport; its reference lists its surfaces."
        ),
        "STORE_UNAVAILABLE": "A store did not answer.",
        "SERVICE_UNAVAILABLE": "A service did not answer.",
        "CONTRACT_VERSION_UNSERVED": "The database is at contract version `{version}`; this "
        "release serves `{min}` up to, not including, `{below}`.",
        "INTERNAL_ERROR": "Mission Control failed. The request id names the fault in its log.",
        # by reason
        "unknown_field": "The request has a field `{field}` that the operation does not take.",
        "missing_field": "The request lacks the field `{field}`.",
        "wrong_type": "The field `{field}` is not {expected}.",
        "document_missing": "The operation takes a document and none was sent.",
        "document_unexpected": "The operation takes no document and one was sent.",
        "request_too_large": "The request is larger than 8,388,608 bytes.",
        "document_unreadable": "The file `{path}` could not be read.",
        "profile_unclear": "No one `missionctl` profile could be read: {found}.",
        "installation_mismatch": "The seed file names `{named}`, and the installation holds "
        "`{held}`.",
        "principal_revoked": "The principal of the agent `{agent}` is revoked, and no credential "
        "is minted for it.",
        "changed": "{changes}",
        "client_too_old": "This server no longer holds the operations of release `{release}`.",
        "client_newer": "Release `{release}` is newer than this server's `{current}`.",
        # keys of their own
        "request_id": "The request id is not 1 to 128 characters of letters, digits, `.`, `_`, "
        "`:` and `-`.",
        "request_not_an_object": "The request is not one JSON object.",
        "setting_missing": "The setting `{setting}` is not set.",
        "setting_wrong_type": "The setting `{setting}` is not {expected}.",
        "custody_unreachable": "The custody bucket `{bucket}` at `{url}` did not answer.",
        "login_unreachable": "The login `{login}` could not reach the database.",
        "seed_missing_field": "The seed file lacks the field `{field}`.",
        "seed_unknown_field": "The seed file has a field `{field}` that the installer does not "
        "take.",
        "seed_wrong_type": "The field `{field}` of the seed file is not well formed.",
        "seed_not_a_mapping": "The seed file `{path}` is not a YAML mapping that a manifest's "
        "rules allow.",
        "no_served_version": "The contract package holds no schema version from `{min}` up to, "
        "not including, `{below}`.",
        "another_version_held": "The database is at contract version `{version}`; this release "
        "installs `{installs}`.",
        "registry_refused": "The operation registry refused the entry `{entry}`: `{cause}`.",
        "shipped_snapshot_refused": "The snapshot this release shipped, `{path}`, cannot be "
        "used: it is missing, does not parse, or its registry_hash is not the hash of its entries "
        "and codes. The request id names the fault in its log.",
        "shipped_snapshot_differs": "The registry of release `{release}` ({hash}) differs from "
        "the snapshot it shipped, release `{shipped_release}` ({shipped_hash}).",
    }
)


# A6 step 3 and 5.5: the remedy of a passing fault `repeat_passing` hands over to a person.
HANDED_OVER_REMEDY = "Tell the person: {reason} could not be reached after {tries} tries."


# The remedies the edge gives where a case asks for another than its code's (7.6: `missionctl`, at
# the release `dev`, refuses a missing snapshot "with the remedy 'run `./dev docs`'").
REMEDY: Mapping[str, str] = MappingProxyType(
    {
        "run_dev_docs": "Run `./dev docs`.",
        "ask_tenant_owner": "Ask the tenant's owner to do it.",
        "ask_the_person": "Ask the person to do it themself.",
    }
)


def why_of(key: str, **words: object) -> str:
    """The sentence of `WHY` under `key`, with `words` filled in."""
    return WHY[key].format(**words)


def edge_code_facts() -> tuple[CodeFacts, ...]:
    """The eleven `CodeFacts` of the edge, each with its status and exit from `EDGE_WIRE` (7.3)."""
    return tuple(
        code_facts(
            code.code,
            EDGE_OWNER,
            code.kind,
            code.retry_safe,
            code.meaning,
            code.remedy,
            status=EDGE_WIRE[code.code][0],
            exit=EDGE_WIRE[code.code][1],
        )
        for code in EDGE_CODES.values()
    )


def fingerprint(code: str, reason: str | None, where: str, document: Hash | None) -> Hash:
    """03's fingerprint (03, 5.9): the hash of the canonical JSON of the code, the document, the
    reason and the pointer. A refusal of the edge is about no document, so `document` is null."""
    return hash_json({"code": code, "document": document, "reason": reason, "where": where})


def edge_refusal(
    code: str,
    name: str,
    *,
    reason: str | None = None,
    why_key: str | None = None,
    remedy_key: str | None = None,
    **words: str,
) -> Refusal:
    """A refusal of the edge, filled as 01's 5.5 gives: `where` empty, `what` the name as the
    caller sent it (or the fixed word that stands for it), a colon and the code's meaning, the
    code's remedy with no edit, or the remedy of `REMEDY` under `remedy_key`. Its `why` is the
    sentence of `WHY` under `why_key`, else under the reason, else under the code, with `words`
    filled in: every `why` of the edge is a template of `WHY`. A reason that is not one of the
    code's raises ValueError: a defect of the caller."""
    facts = EDGE_CODES[code]
    if reason is not None and not facts.open_reasons and reason not in facts.reasons:
        raise ValueError(f"{reason} is not a reason of {code}")
    key = why_key or (reason if reason is not None and reason in WHY else code)
    return Refusal(
        code=code,
        reason=reason,
        where=JsonPointer(""),
        what=f"{name}: {facts.meaning}",
        why=why_of(key, **words),
        retry_safe=facts.retry_safe,
        remedy=Remedy(text=facts.remedy if remedy_key is None else REMEDY[remedy_key], edit=None),
        see=f"refusal:{code}",
        kind=facts.kind,
        fingerprint=fingerprint(code, reason, "", None),
        detail_ref=None,
    )


def fault_refusal(request_id: str, what: str, error: Exception) -> Refusal:
    """A5, step 0, the mapping of faults: `StoreUnavailable` and `ServiceUnavailable` with their
    reason; any other fault logged with the request id and refused `INTERNAL_ERROR`, with nothing
    of its own text (R-01-62).

    Here rather than in the dispatcher because the start-up checks of the scheduler and work
    processes use it too, and they never import the dispatcher (`imports.engine_door`).

    Used by: OperationDispatcher, dispatch_local, startup, bootstrap/serving."""
    if isinstance(error, StoreUnavailable):
        return edge_refusal("STORE_UNAVAILABLE", what, reason=error.reason)
    if isinstance(error, ServiceUnavailable):
        return edge_refusal("SERVICE_UNAVAILABLE", what, reason=error.reason)
    log_event(
        "fault",
        level=logging.ERROR,
        error=error,
        request_id=request_id,
        fault=type(error).__name__,
    )
    return edge_refusal("INTERNAL_ERROR", what)


def request_invalid(
    name: str, reason: str, *, remedy_key: str | None = None, **words: str
) -> Refusal:
    """`REQUEST_INVALID` with a reason, its `why` chosen by `edge_refusal` (the reason's sentence)
    with `words` filled in, and its remedy the code's, or `REMEDY[remedy_key]`."""
    return edge_refusal("REQUEST_INVALID", name, reason=reason, remedy_key=remedy_key, **words)


def log_event(
    event: str,
    *,
    level: int = logging.WARNING,
    error: BaseException | None = None,
    logger: logging.Logger = EDGE_LOG,
    **facts: JsonValue,
) -> None:
    """One JSON line of the log, with the key `event` and the facts given (the request id among
    them where there is one); `error`, when given, is logged with the line, its traceback
    included. The one writer of the edge's log lines (`credential_refused`, `fault`, `defect`)."""
    line = json.dumps({"event": event, **facts}, sort_keys=True, ensure_ascii=False)
    logger.log(level, line, exc_info=error)
