"""The edge's eleven registered refusal codes (01, 7.6; `CONFIRMATION_REQUIRED` from U23)."""

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from mission_control.domain.engine.compiler.compile_types import CodeEntry
from mission_control.domain.engine.compiler.findings import FailureKind

EDGE_OWNER = "Operation dispatcher"

# The status of the API and the exit of `missionctl` of each code of the edge (7.6, the table).
EDGE_WIRE: Mapping[str, tuple[int, int]] = MappingProxyType(
    {
        "UNAUTHENTICATED": (401, 3),
        "KIND_NOT_ALLOWED": (403, 3),
        "PERSON_ONLY": (403, 3),
        "CONFIRMATION_REQUIRED": (403, 3),
        "OPERATION_UNKNOWN": (404, 1),
        "REQUEST_INVALID": (400, 1),
        "CLIENT_CONTRACT_CHANGED": (409, 1),
        "STORE_UNAVAILABLE": (503, 4),
        "SERVICE_UNAVAILABLE": (503, 4),
        "CONTRACT_VERSION_UNSERVED": (503, 1),
        "INTERNAL_ERROR": (500, 5),
    }
)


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
        ("not_tenant_owner", "not_self"),
        "Only a person may do this.",
        "Ask a person to do it.",
    ),
    # A spec that `needs` `fresh_passkey`: the act takes effect only from its page, confirmed
    # there. PERSON_ONLY would mislead a person who called directly; the remedy names the next step.
    EdgeCode(
        "CONFIRMATION_REQUIRED",
        "needs_person",
        False,
        (),
        "This act takes effect only when a person confirms it on its page with a passkey.",
        "Stage it with access_request; the person confirms it on the page.",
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


def compiler_entries() -> tuple[CodeEntry, ...]:
    return tuple(
        CodeEntry(
            code.code,
            "refusal",
            EDGE_OWNER,
            code.reasons,
            code.kind,
            code.retry_safe,
            code.meaning,
            code.remedy,
        )
        for code in EDGE_CODES.values()
    )
