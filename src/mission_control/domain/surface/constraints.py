"""The limits a request field may carry, declared once on an operation's spec.

A limit is data: a whole-number range, a length, a pattern, a fixed list of values, or "given
only together with another field". The spec declares it (`constraints={"limit": (Range(1, 10),)}`),
or a field of a type this design owns carries it (`limit: Annotated[int, Range(1, 100)] = 25`).
From that one declaration the published request schema gains `minimum`, `maximum`,
`minLength`, `maxLength`, `minItems`, `maxItems`, `pattern`, `enum` or `dependentRequired`, and
the edge refuses a value outside it before any handler runs.

Used by: the spec rules and `materialize` (domain/surface), and `parse_checked`
(application/edge/request_parse.py), which holds a parsed request to these limits.
Spec: 01 §A5 (layer 1 of validation).
"""

import re
import types
import typing
from collections.abc import Mapping
from dataclasses import dataclass, fields, is_dataclass
from typing import Annotated, Any, Literal, cast, get_args, get_origin

from mission_control.domain.json_value import JsonValue
from mission_control.domain.surface.schema_shape import shape


@dataclass(frozen=True)
class Range:
    """A whole number from `low` to `high`, both included."""

    low: int
    high: int

    def expected(self) -> str:
        """Return the limit in words, as the refusal and the docs say it."""
        return f"an integer from {self.low:,} to {self.high:,}"

    def allows(self, value: object) -> bool:
        """Return True when `value` is a whole number inside the range (never a bool)."""
        return type(value) is int and self.low <= value <= self.high

    def schema(self) -> dict[str, JsonValue]:
        """Return the JSON Schema keywords that publish this limit."""
        return {"minimum": self.low, "maximum": self.high}


@dataclass(frozen=True)
class Length:
    """A text of `low` to `high` characters, or (unit="items") a list of `low` to `high` items.

    Characters, not bytes: a rule on UTF-8 bytes is a domain rule and stays in its service.
    """

    low: int
    high: int
    unit: Literal["characters", "items"] = "characters"

    def expected(self) -> str:
        """Return the limit in words, as the refusal and the docs say it."""
        if self.unit == "items":
            return f"a list of {self.low:,} to {self.high:,} items"
        return f"a text of {self.low:,} to {self.high:,} characters"

    def allows(self, value: object) -> bool:
        """Return True when `value` is a text or list whose length is inside the limit."""
        kinds = (tuple, list, frozenset) if self.unit == "items" else (str,)
        return isinstance(value, kinds) and self.low <= len(value) <= self.high

    def schema(self) -> dict[str, JsonValue]:
        """Return the JSON Schema keywords that publish this limit."""
        if self.unit == "items":
            return {"minItems": self.low, "maxItems": self.high}
        return {"minLength": self.low, "maxLength": self.high}


@dataclass(frozen=True)
class Pattern:
    """A text that matches `regex` from start to end.

    `regex` carries no anchors; `schema` adds them. `says` is the limit in plain words, for the
    refusal sentence and the docs.
    """

    regex: str
    says: str

    def expected(self) -> str:
        """Return the limit in words, as the refusal and the docs say it."""
        return self.says

    def allows(self, value: object) -> bool:
        """Return True when `value` is a text the whole of which matches the pattern."""
        return isinstance(value, str) and re.fullmatch(self.regex, value) is not None

    def schema(self) -> dict[str, JsonValue]:
        """Return the JSON Schema keyword that publishes this limit, anchored."""
        return {"pattern": f"^(?:{self.regex})$"}


@dataclass(frozen=True)
class OneOf:
    """One of a fixed list of values. A tuple, so the published schema keeps one order."""

    values: tuple[JsonValue, ...]

    def expected(self) -> str:
        """Return the limit in words, as the refusal and the docs say it."""
        return "one of " + ", ".join(f"`{value}`" for value in self.values)

    def allows(self, value: object) -> bool:
        """Return True when `value` is one of the values, of the same JSON type."""
        return any(type(value) is type(option) and value == option for option in self.values)

    def schema(self) -> dict[str, JsonValue]:
        """Return the JSON Schema keyword that publishes this limit."""
        return {"enum": list(self.values)}


@dataclass(frozen=True)
class GivenWith:
    """This field may be given only together with `other` (find's `after` needs its `stamp`).

    Named apart from the spec's `needs`, which is a condition on the caller, not on a field. Both
    fields are top-level fields of the request (a spec rule), as `dependentRequired` can say only
    that. The edge reads a field sent as null as not given; the published schema is stricter there,
    which only ever asks a caller for less.
    """

    other: str

    def expected(self) -> str:
        """Return the limit in words, as the docs say it."""
        return f"given together with `{self.other}`"


Constraint = Range | Length | Pattern | OneOf | GivenWith

# Shared limits, so the same thing is spelled the same way at every operation.
# A content hash as Mission Control writes one everywhere (canonical_json.Hash).
SHA256_HASH = Pattern(r"sha256:[0-9a-f]{64}", "a sha256 hash (`sha256:` and 64 hexadecimal digits)")
# A context file's ref and a takeover's file name: what the services have always accepted.
SHORT_NAME = Pattern(
    r"[A-Za-z][A-Za-z0-9_-]{0,63}", "a name of 1 to 64 letters, digits, `_` and `-`, a letter first"
)
# A Postgres `integer` key above zero: an attempt, a revision, a round, a generation.
POSITIVE_INT32 = Range(1, 2**31 - 1)
# A Postgres `bigint` position in a log, from its start.
POSITION = Range(0, 2**63 - 1)
# The database's address columns hold 1 to 900 characters (a unit, an attempt, a session).
ADDRESS_CHARS = 900


def _annotated(hint: object) -> tuple[Constraint, ...]:
    """Return the limits written on a field's own type with `Annotated[...]`."""
    if get_origin(hint) is Annotated:
        metadata = getattr(hint, "__metadata__", ())
        return tuple(item for item in metadata if isinstance(item, Constraint))
    found: tuple[Constraint, ...] = ()
    for argument in get_args(hint):  # `Annotated[int, Range(...)] | None`
        found += _annotated(argument)
    return found


def constraints_of(
    request_type: type, declared: Mapping[str, tuple[Constraint, ...]]
) -> dict[str, tuple[Constraint, ...]]:
    """Return every limit of a request type, by field path.

    A path is a field name, or `outer.inner` for a field of a nested dataclass
    (`target.attempt`).

    Args:
        request_type: The operation's request dataclass.
        declared: The limits its spec declares, by path.

    Returns:
        The field's own `Annotated` limits, then the spec's, by path.
    """
    found: dict[str, tuple[Constraint, ...]] = {}
    hints = typing.get_type_hints(request_type, include_extras=True)
    for request_field in fields(request_type):
        on_type = _annotated(hints[request_field.name])
        if on_type:
            found[request_field.name] = on_type
    for path, extra in declared.items():
        found[path] = (*found.get(path, ()), *extra)
    return found


def _unwrapped(field_type: Any) -> Any:
    """Return a field's type with `NewType` and `X | None` peeled off, to reach a dataclass."""
    while isinstance(field_type, typing.NewType):
        field_type = field_type.__supertype__
    if get_origin(field_type) in (typing.Union, types.UnionType):
        others = [member for member in get_args(field_type) if member is not type(None)]
        if len(others) == 1:
            return _unwrapped(others[0])
    return field_type


def field_type_at(request_type: type, path: str) -> Any | None:
    """Return the type of the field a path names, or None when no such field exists."""
    current: Any = request_type
    for part in path.split("."):
        current = _unwrapped(current)
        if not (isinstance(current, type) and is_dataclass(current)):
            return None
        hints = typing.get_type_hints(current)
        if part not in hints:
            return None
        current = hints[part]
    return current


def field_exists(request_type: type, path: str) -> bool:
    """Return True when `path` names a field of the request, or of a nested dataclass in it."""
    return field_type_at(request_type, path) is not None


def _with_rule(schema: Mapping[str, JsonValue], rule: Constraint) -> dict[str, JsonValue]:
    """Return one property's schema with one limit written in.

    A nullable field (`anyOf` with a null branch) takes the limit on its other branches. A
    `OneOf` replaces an `enum` the type already gives: the spec rules allow only a narrower list.
    """
    branches = schema.get("anyOf")
    if isinstance(branches, list):
        return {
            **schema,
            "anyOf": [
                branch
                if not isinstance(branch, Mapping) or branch.get("type") == "null"
                else _with_rule(branch, rule)
                for branch in branches
            ],
        }
    if isinstance(rule, OneOf):
        return {key: value for key, value in schema.items() if key != "enum"} | rule.schema()
    if isinstance(rule, GivenWith):
        return dict(schema)
    return {**schema, **rule.schema()}


def _copied(value: JsonValue) -> JsonValue:
    """Return a deep copy of a schema, so the shape it was made from is never changed."""
    if isinstance(value, Mapping):
        return {key: _copied(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_copied(item) for item in value]
    return value


def _properties_at(schema: dict[str, JsonValue], parents: list[str]) -> dict[str, JsonValue]:
    """Return the `properties` object of the nested object a path's parents lead to.

    `shape` writes every object as a dict with `properties`, so the casts only name what it made.
    """
    holder = schema
    for part in parents:
        child = cast(dict[str, JsonValue], cast(dict[str, JsonValue], holder["properties"])[part])
        branches = child.get("anyOf")
        if isinstance(branches, list):  # an optional nested object: take its object branch
            child = next(
                branch
                for branch in branches
                if isinstance(branch, dict) and branch.get("type") == "object"
            )
        holder = child
    return cast(dict[str, JsonValue], holder["properties"])


def constrained_schema(
    schema: Mapping[str, JsonValue], constraints: Mapping[str, tuple[Constraint, ...]]
) -> dict[str, JsonValue]:
    """Return a request schema with every limit written in as JSON Schema keywords.

    This is what an agent sees as a tool's input schema, and what the contract hash covers.
    With no limits the result equals the schema given.

    Args:
        schema: The request schema as `shape` makes it.
        constraints: The limits by field path (`constraints_of`).

    Returns:
        A new schema; `dependentRequired` at the top holds every `GivenWith`.
    """
    result = _copied(dict(schema))
    assert isinstance(result, dict)
    given_with: dict[str, list[JsonValue]] = {}
    for path, rules in constraints.items():
        *parents, name = path.split(".")
        properties = _properties_at(result, parents)
        for rule in rules:
            if isinstance(rule, GivenWith):
                given_with.setdefault(name, []).append(rule.other)
            property_schema = properties[name]
            assert isinstance(property_schema, Mapping)
            properties[name] = _with_rule(property_schema, rule)
    if given_with:
        result["dependentRequired"] = dict(given_with)
    return result


def request_schema_of(
    request_type: type, declared: Mapping[str, tuple[Constraint, ...]]
) -> dict[str, JsonValue]:
    """Return the request schema an operation publishes: its shape with its limits written in.

    The one place the constrained schema is made. The registry's facts and contract hash read it
    for every entry; with no limits it equals `shape(request_type)`.

    Args:
        request_type: The operation's request dataclass.
        declared: The limits its spec declares, by field path.

    Returns:
        The JSON Schema of the request.
    """
    return constrained_schema(shape(request_type), constraints_of(request_type, declared))
