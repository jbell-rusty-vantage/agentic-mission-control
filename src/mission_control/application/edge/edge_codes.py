"""The ten codes of the edge (01, 7.6; R-01-60), the refusals the edge makes with them (5.5), and
the one JSON log line of the edge.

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
from dataclasses import dataclass
from types import MappingProxyType

from mission_control.domain.surface.edge_types import (
    CodeFacts,
    FailureKind,
    Hash,
    JsonValue,
    Refusal,
    Remedy,
)
from mission_control.domain.surface.operation_registry import code_facts, hash_json

EDGE_OWNER = "Operation dispatcher"
EDGE_LOG = logging.getLogger("mission_control.edge")


@dataclass(frozen=True)
class EdgeCode:
    """One code of the edge, as the two tables of 7.6 give it. `reasons` are the code's reasons;
    `open_reasons` is true where other specifications register more (`SERVICE_UNAVAILABLE`)."""

    code: str
    kind: FailureKind
    retry_safe: bool
    reasons: tuple[str, ...]
    meaning: str
    remedy: str
    open_reasons: bool = False


_CODES = (
    EdgeCode(
        "UNAUTHENTICATED",
        "needs_person",
        False,
        (),
        "The call carried no credential that Mission Control accepts.",
        "Sign in again and repeat the call. On a local installation, run "
        "`mission-control install --mint`.",
    ),
    EdgeCode(
        "KIND_NOT_ALLOWED",
        "needs_person",
        False,
        (),
        "A principal of this kind may not call this operation.",
        "Call it with a credential of a kind the operation allows.",
    ),
    EdgeCode(
        "PERSON_ONLY",
        "needs_person",
        False,
        (),
        "Only a person may do this.",
        "Ask a person to do it.",
    ),
    EdgeCode(
        "OPERATION_UNKNOWN",
        "fixable",
        False,
        ("no_such_name", "wrong_mode", "not_on_transport"),
        "No operation of that name can be called this way.",
        "Use a name, a mode and a surface from this release's list of operations.",
    ),
    EdgeCode(
        "REQUEST_INVALID",
        "fixable",
        False,
        (
            "unknown_field",
            "missing_field",
            "wrong_type",
            "document_missing",
            "document_unexpected",
            "request_too_large",
            "document_unreadable",
            "profile_unclear",
            "installation_mismatch",
            "principal_revoked",
        ),
        "The request does not fit the operation.",
        "Send the fields the operation names, each with its type.",
    ),
    EdgeCode(
        "CLIENT_CONTRACT_CHANGED",
        "fixable",
        False,
        ("changed", "client_too_old", "client_newer"),
        "The operation changed since this client was built.",
        "Update the client to the server's release, then send the act again.",
    ),
    EdgeCode(
        "STORE_UNAVAILABLE",
        "passing",
        True,
        ("database", "object_storage"),
        "A store did not answer.",
        "Send the same call again.",
    ),
    EdgeCode(
        "SERVICE_UNAVAILABLE",
        "passing",
        True,
        ("temporal", "mission_control"),
        "A service did not answer.",
        "Send the same call again.",
        open_reasons=True,
    ),
    EdgeCode(
        "CONTRACT_VERSION_UNSERVED",
        "needs_person",
        False,
        (),
        "The database's contract version is outside the range this release serves.",
        "Install the schema version this release serves, or start the release that serves the "
        "database's version.",
    ),
    EdgeCode(
        "INTERNAL_ERROR",
        "needs_person",
        False,
        (),
        "Mission Control failed.",
        "Give the request id to the installation's owner.",
    ),
)

EDGE_CODES: Mapping[str, EdgeCode] = MappingProxyType({code.code: code for code in _CODES})

# The status of the API and the exit of `missionctl` of each code of the edge (7.6, the table).
EDGE_WIRE: Mapping[str, tuple[int, int]] = MappingProxyType(
    {
        "UNAUTHENTICATED": (401, 3),
        "KIND_NOT_ALLOWED": (403, 3),
        "PERSON_ONLY": (403, 3),
        "OPERATION_UNKNOWN": (404, 1),
        "REQUEST_INVALID": (400, 1),
        "CLIENT_CONTRACT_CHANGED": (409, 1),
        "STORE_UNAVAILABLE": (503, 4),
        "SERVICE_UNAVAILABLE": (503, 4),
        "CONTRACT_VERSION_UNSERVED": (503, 1),
        "INTERNAL_ERROR": (500, 5),
    }
)

# Every `why` of a refusal of the edge (5.5 and 7.6's tables), a word in braces filled in: by code
# where one sentence serves the code, by reason where the reason gives its own, and by a key of its
# own where the start-up, the installer or `missionctl` needs another sentence.
WHY: Mapping[str, str] = MappingProxyType(
    {
        # by code
        "UNAUTHENTICATED": "The credential was missing or was not accepted.",
        "KIND_NOT_ALLOWED": "A principal of kind `{kind}` may not call this operation.",
        "PERSON_ONLY": "Only a person may do this.",
        "OPERATION_UNKNOWN": "No operation of that name can be called this way.",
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
REMEDY: Mapping[str, str] = MappingProxyType({"run_dev_docs": "Run `./dev docs`."})


def why_of(key: str, **words: object) -> str:
    """The sentence of `WHY` under `key`, with `words` filled in."""
    return WHY[key].format(**words)


def edge_code_facts() -> tuple[CodeFacts, ...]:
    """The ten `CodeFacts` of the edge, each with its status and exit from `EDGE_WIRE` (7.3)."""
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
        for code in _CODES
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
        where="",
        what=f"{name}: {facts.meaning}",
        why=why_of(key, **words),
        retry_safe=facts.retry_safe,
        remedy=Remedy(text=facts.remedy if remedy_key is None else REMEDY[remedy_key], edit=None),
        see=f"refusal:{code}",
        kind=facts.kind,
        fingerprint=fingerprint(code, reason, "", None),
        detail_ref=None,
    )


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
