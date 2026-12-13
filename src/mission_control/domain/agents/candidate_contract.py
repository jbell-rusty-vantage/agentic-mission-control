"""Validate the public fields of a restricted KS candidate before recording its revision.

The wire contract is CandidateInput in KS host/knowledge-operation/output-candidate.ts.
Only KS can establish whether these identifiers exist and support the report.
"""

import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from importlib.resources import files

from mission_control.domain.json_value import JsonValue

# The host applies the byte limit in addition to its character limit.
BODY_LIMIT = 32_768
ITEM_LIMIT = 128
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@-]{0,199}")


@dataclass(frozen=True)
class RegistrationRoute:
    """The nonsecret part of the dispatcher grant a reader must match."""

    mc_tenant: str
    mc_application: str
    tenant: str
    application: str
    binding: str
    target: str
    content_types: tuple[str, ...]


@dataclass(frozen=True)
class CandidateShape:
    """One exact variant of the KS candidate union, independent of the profile's name."""

    facets: tuple[str, ...]
    spans: bool
    application: str
    binding: str


# Public projection of the supported wire variants. A descriptor cannot grant access.
def _load_shapes() -> dict[str, CandidateShape]:
    source = files(__package__).joinpath("candidate_profiles.v1.json")
    return {
        name: CandidateShape(tuple(row["facets"]), row["spans"], row["application"], row["binding"])
        for name, row in json.loads(source.read_text(encoding="utf-8")).items()
    }


_SHAPES = _load_shapes()


def candidate_shape(registration: Mapping[str, JsonValue]) -> CandidateShape | None:
    """Resolve only the selected version. Historical untyped registrations have no wire shape."""
    return _SHAPES.get(str(registration.get("content_type")))


def _identifier(value: object) -> bool:
    return isinstance(value, str) and _IDENTIFIER.fullmatch(value) is not None


def candidate_checks_passed(state: object, checks: object) -> bool:
    """Share the same fail-closed result for agent receipts and application export."""
    if state != "restricted_candidate" or not isinstance(checks, list) or not checks:
        return False
    has_citations = False
    for check in checks:
        if not isinstance(check, dict) or check.get("ok") is not True or check.get("missing") != []:
            return False
        if not _identifier(check.get("name")):
            return False
        has_citations |= check["name"] == "uses_cite_assertions"
    return has_citations


def _spans(value: JsonValue, assertions: set[str]) -> bool:
    if not isinstance(value, list) or not 1 <= len(value) <= ITEM_LIMIT:
        return False
    covered: set[str] = set()
    for row in value:
        if not isinstance(row, dict) or set(row) != {"assertion", "span"}:
            return False
        assertion = row["assertion"]
        if (
            not isinstance(assertion, str)
            or assertion not in assertions
            or not _identifier(row["span"])
        ):
            return False
        covered.add(assertion)
    return covered == assertions


def candidate_errors(
    registration: Mapping[str, JsonValue], stated: Mapping[str, JsonValue], data: bytes
) -> Iterator[tuple[str, str, str]]:
    """Give the agent repairable field errors before a candidate can enter the outbox."""
    shape = candidate_shape(registration)
    required = registration.get("required_facets", [])
    facets = stated.get("facets")
    if isinstance(required, (tuple, list)):
        for facet in required:
            value = (
                facets.get(facet) if isinstance(facets, dict) and isinstance(facet, str) else None
            )
            if not isinstance(value, str) or not value.strip():
                yield f"/stated/facets/{facet}", "facet", f"Supply the required {facet} facet."
    citations = stated.get("assertions")
    if (
        not isinstance(citations, list)
        or not citations
        or any(not isinstance(item, str) or not item for item in citations)
    ):
        yield "/stated/assertions", "evidence", "Supply the assertion IDs cited by this report."
        return
    if shape is None:
        return
    if not data or len(data) > BODY_LIMIT:
        yield "/value", "candidate_size", f"Submit 1 to {BODY_LIMIT} UTF-8 bytes."
    else:
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            yield "/value", "form", "The candidate must be UTF-8 text."
    if (
        not isinstance(facets, dict)
        or set(facets) != set(shape.facets)
        or not all(_identifier(value) for value in facets.values())
    ):
        yield "/stated/facets", "facet", f"Use only these ID fields: {', '.join(shape.facets)}."
    if len(citations) > ITEM_LIMIT or not all(_identifier(item) for item in citations):
        yield "/stated/assertions", "evidence", f"Use 1 to {ITEM_LIMIT} valid assertion IDs."
    elif shape.spans and not _spans(stated.get("evidence"), {str(item) for item in citations}):
        yield (
            "/stated/evidence",
            "evidence",
            f"Supply up to {ITEM_LIMIT} assertion/span ID pairs covering every cited assertion.",
        )
    elif not shape.spans and "evidence" in stated:
        yield "/stated/evidence", "evidence", "Omit evidence for this content type."
