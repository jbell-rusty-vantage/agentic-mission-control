"""Defect: a spec's declared limits and its examples disagree, or the edge misreads a limit.

Every example that expects a reply parses within its operation's limits, and every example that
expects REQUEST_INVALID is refused by them, so a limit and its examples cannot drift apart. The
smaller tests pin how a limit is published and how a refusal names it (U14, SPEC section 9).
"""

from dataclasses import dataclass
from pathlib import Path

import pytest

from mission_control.application.domains import DOMAINS
from mission_control.application.edge.request_parse import ParseError, parse_checked
from mission_control.domain.surface.constraints import (
    GivenWith,
    Length,
    OneOf,
    Range,
    constrained_schema,
    constraints_of,
    request_schema_of,
)
from mission_control.domain.surface.operation_spec import Example, OperationSpec
from mission_control.domain.surface.schema_shape import shape

ROOT = Path(__file__).resolve().parents[2]
CASES = [
    pytest.param(spec, example, id=f"{spec.name}: {example.title}")
    for domain in DOMAINS
    for spec in domain.specs
    for example in spec.examples
    if example.expect in ("reply", "REQUEST_INVALID")
]


def _parse(spec: OperationSpec, example: Example) -> object:
    fields = dict(example.request)
    document = None
    if spec.document_field is not None:
        # The document is sent apart from the fields; an example may name it in either place.
        named = fields.pop(spec.document_field, None) or example.document
        path = ROOT / str(named) if named else None
        document = path.read_bytes() if path is not None and path.is_file() else b"document"
    return parse_checked(
        spec.request,
        fields,
        document,
        spec.document_field,
        constraints_of(spec.request, spec.constraints),
    )


@pytest.mark.parametrize(("spec", "example"), CASES)
def test_each_example_agrees_with_its_limits(spec: OperationSpec, example: Example) -> None:
    if example.expect == "reply":
        _parse(spec, example)
        return
    with pytest.raises(ParseError) as refused:
        _parse(spec, example)
    # Refused by a declared limit, not by a missing field or a wrong type.
    limits = constraints_of(spec.request, spec.constraints)
    partners = {
        rule.other for rules in limits.values() for rule in rules if isinstance(rule, GivenWith)
    }
    if refused.value.reason == "missing_field":
        assert refused.value.field in partners
    else:
        assert refused.value.reason == "wrong_type" and refused.value.field in limits


@dataclass(frozen=True)
class Target:
    attempt: int


@dataclass(frozen=True)
class Probe:
    limit: int = 5
    after: str | None = None
    stamp: str | None = None
    kind: str | None = None
    target: Target | None = None


LIMITS = {
    "limit": (Range(1, 10),),
    "after": (GivenWith("stamp"),),
    "kind": (OneOf(("a", "b")),),
    "target.attempt": (Range(0, 3),),
}


def test_a_refusal_names_the_field_and_its_limit() -> None:
    with pytest.raises(ParseError) as refused:
        parse_checked(Probe, {"limit": 50}, None, None, LIMITS)
    assert (refused.value.reason, refused.value.field) == ("wrong_type", "limit")
    assert refused.value.expected == "an integer from 1 to 10"


def test_a_field_given_without_its_partner_is_missing_the_partner() -> None:
    with pytest.raises(ParseError) as refused:
        parse_checked(Probe, {"after": "7f3a"}, None, None, LIMITS)
    assert (refused.value.reason, refused.value.field) == ("missing_field", "stamp")


def test_a_nested_limit_is_checked_and_an_absent_parent_is_not() -> None:
    with pytest.raises(ParseError) as refused:
        parse_checked(Probe, {"target": {"attempt": 9}}, None, None, LIMITS)
    assert refused.value.field == "target.attempt"
    assert parse_checked(Probe, {}, None, None, LIMITS) == Probe()


def test_the_published_schema_carries_each_limit_on_the_non_null_branch() -> None:
    schema = constrained_schema(shape(Probe), LIMITS)
    properties = schema["properties"]
    assert isinstance(properties, dict)
    assert properties["limit"] == {"type": "integer", "minimum": 1, "maximum": 10}
    kind_branches = properties["kind"]["anyOf"]
    assert {"type": "string", "enum": ["a", "b"]} in kind_branches
    assert {"type": "null"} in kind_branches
    assert schema["dependentRequired"] == {"after": ["stamp"]}


def test_no_limit_publishes_the_bare_shape() -> None:
    bare = next(spec for domain in DOMAINS for spec in domain.specs if not spec.constraints)
    assert request_schema_of(bare.request, bare.constraints) == shape(bare.request)
    assert constrained_schema(shape(Probe), {}) == shape(Probe)


def test_a_length_of_items_counts_a_list() -> None:
    assert Length(1, 2, "items").allows(("a",)) and not Length(1, 2, "items").allows(())
    assert not Length(0, 3).allows(["abc"])
