"""The ten codes of the edge (01, 7.6; R-01-60), and the refusals the edge makes with them (5.5).

Their owner in the registry of codes is the Operation dispatcher. No handler returns one: a handler
that does is a defect, turned into `INTERNAL_ERROR`. `EDGE_WIRE` holds their status and exit, which
no other owner states (7.3). At build step 1 the bootstrap makes the snapshot's codes from this file
alone (`edge_code_facts`), one of step 1's stand-ins (01, 2.4), until the compiler's registry of
codes exists at step 2.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from mission_control.domain.surface.edge_types import (
    CodeFacts,
    FailureKind,
    Hash,
    Refusal,
    Remedy,
)
from mission_control.domain.surface.operation_registry import code_facts, hash_json

EDGE_OWNER = "Operation dispatcher"


@dataclass(frozen=True)
class EdgeCode:
    """One code of the edge, as the two tables of 7.6 give it."""

    code: str
    kind: FailureKind
    retry_safe: bool
    reasons: tuple[str, ...]
    meaning: str
    remedy: str
    why: str  # the sentence of the table; "" where each reason gives its own


_CODES = (
    EdgeCode(
        "UNAUTHENTICATED",
        "needs_person",
        False,
        (),
        "The call carried no credential that Mission Control accepts.",
        "Sign in again and repeat the call. On a local installation, run "
        "`mission-control install --mint`.",
        "The credential was missing or was not accepted.",
    ),
    EdgeCode(
        "KIND_NOT_ALLOWED",
        "needs_person",
        False,
        (),
        "A principal of this kind may not call this operation.",
        "Call it with a credential of a kind the operation allows.",
        "A principal of kind `{kind}` may not call this operation.",
    ),
    EdgeCode(
        "PERSON_ONLY",
        "needs_person",
        False,
        (),
        "Only a person may do this.",
        "Ask a person to do it.",
        "Only a person may do this.",
    ),
    EdgeCode(
        "OPERATION_UNKNOWN",
        "fixable",
        False,
        ("no_such_name", "wrong_mode", "not_on_transport"),
        "No operation of that name can be called this way.",
        "Use a name, a mode and a surface from this release's list of operations.",
        "No operation of that name can be called this way.",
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
        "",
    ),
    EdgeCode(
        "CLIENT_CONTRACT_CHANGED",
        "fixable",
        False,
        ("changed", "client_too_old", "client_newer"),
        "The operation changed since this client was built.",
        "Update the client to the server's release, then send the act again.",
        "",
    ),
    EdgeCode(
        "STORE_UNAVAILABLE",
        "passing",
        True,
        ("database", "object_storage"),
        "A store did not answer.",
        "Send the same call again.",
        "A store did not answer.",
    ),
    EdgeCode(
        "SERVICE_UNAVAILABLE",
        "passing",
        True,
        ("temporal", "mission_control"),
        "A service did not answer.",
        "Send the same call again.",
        "A service did not answer.",
    ),
    EdgeCode(
        "CONTRACT_VERSION_UNSERVED",
        "needs_person",
        False,
        (),
        "The database's contract version is outside the range this release serves.",
        "Install the schema version this release serves, or start the release that serves the "
        "database's version.",
        "The database is at contract version `{version}`; this release serves `{min}` up to, "
        "not including, `{below}`.",
    ),
    EdgeCode(
        "INTERNAL_ERROR",
        "needs_person",
        False,
        (),
        "Mission Control failed.",
        "Give the request id to the installation's owner.",
        "Mission Control failed. The request id names the fault in its log.",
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

# The `why` of each reason of REQUEST_INVALID and CLIENT_CONTRACT_CHANGED (7.6, the last table);
# a word in braces is filled in.
REASON_WHY: Mapping[str, str] = MappingProxyType(
    {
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
        "principal_revoked": "The principal of the agent `{name}` is revoked, and no credential "
        "is minted for it.",
        "client_too_old": "This server no longer holds the operations of release `{release}`.",
        "client_newer": "Release `{release}` is newer than this server's `{current}`.",
    }
)

REQUEST_ID_WHY = (
    "The request id is not 1 to 128 characters of letters, digits, `.`, `_`, `:` and `-`."
)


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
    code: str, name: str, *, reason: str | None = None, why: str | None = None
) -> Refusal:
    """A refusal of the edge, filled as 01's 5.5 gives: `where` empty, `what` the name as the
    caller sent it (or the fixed word that stands for it), a colon and the code's meaning, `why`
    the table's sentence unless one is given, the code's remedy with no edit."""
    facts = EDGE_CODES[code]
    return Refusal(
        code=code,
        reason=reason,
        where="",
        what=f"{name}: {facts.meaning}",
        why=facts.why if why is None else why,
        retry_safe=facts.retry_safe,
        remedy=Remedy(text=facts.remedy, edit=None),
        see=f"refusal:{code}",
        kind=facts.kind,
        fingerprint=fingerprint(code, reason, "", None),
        detail_ref=None,
    )


def request_invalid(name: str, reason: str, **words: str) -> Refusal:
    """`REQUEST_INVALID` with a reason, its `why` the reason's sentence with `words` filled in."""
    return edge_refusal(
        "REQUEST_INVALID", name, reason=reason, why=REASON_WHY[reason].format(**words)
    )
