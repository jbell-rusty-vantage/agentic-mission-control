"""Check declarations before the API binds handlers or the snapshot tool publishes facts.

The groups below check what an operation accepts, does and returns. Only the snapshot tool
also checks repository files, since the running API does not need a SQL checkout. `check_profiles`
checks the agent tool profiles against the specs.
"""

import inspect
import re
import types
import typing
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import fields, is_dataclass
from typing import Literal, get_args, get_origin, get_type_hints

from mission_control.domain.surface.constraints import (
    Constraint,
    GivenWith,
    Length,
    OneOf,
    Pattern,
    Range,
    field_exists,
    field_type_at,
)
from mission_control.domain.surface.edge_catalog import EDGE_CODES
from mission_control.domain.surface.operation_registry import OPERATION_NAME, OPERATION_NAME_LONGEST
from mission_control.domain.surface.operation_spec import Domain, OperationSpec, ToolProfile

# The command line's name, which no text an MCP tool carries may hold (R-01-46).
_COMMAND_LINE = "missionctl"


def _check_identity(domain: Domain, spec: OperationSpec, methods: set[str]) -> list[str]:
    problems: list[str] = []
    if not spec.name.startswith(f"{domain.name}_"):
        problems.append(f"name must start with '{domain.name}_'")
    if len(spec.name) > OPERATION_NAME_LONGEST or not OPERATION_NAME.fullmatch(spec.name):
        problems.append("name must fit the registry's length and word limits")
    if spec.name not in methods:
        problems.append(f"{domain.handlers.__name__} has no method {spec.name}")
    if spec.name not in domain.services:
        problems.append("the domain's `services` table does not say which service it calls")
    if (spec.today is not None) != (spec.status == "today"):
        problems.append("today must be set exactly when status is 'today'")
    return problems


def _check_errors(spec: OperationSpec, codes: Collection[str]) -> list[str]:
    problems: list[str] = []
    for code in spec.refuses:
        if code not in codes:
            problems.append(f"refuses unknown code {code}")
        elif code in EDGE_CODES:
            problems.append(f"{code} is an edge code; it is added automatically")
    return problems


def _check_needs(spec: OperationSpec) -> list[str]:
    """`self_outside_production` only loosens `fresh_passkey`; `needs_by_kind` keys are values of
    the request's `kind` Literal, so that each extra need can be reached."""
    problems: list[str] = []
    for needs in (spec.needs, *spec.needs_by_kind.values()):
        if "self_outside_production" in needs and "fresh_passkey" not in needs:
            problems.append("self_outside_production is a need only beside fresh_passkey")
    if spec.needs_by_kind:
        kinds = _literal_values(get_type_hints(spec.request).get("kind"))
        for kind in spec.needs_by_kind:
            if kinds is None or kind not in kinds:
                problems.append(f"needs_by_kind names {kind}, not a value of the request's `kind`")
    return problems


def _check_behaviour(spec: OperationSpec) -> list[str]:
    problems: list[str] = []
    if spec.mode == "read" and spec.effect != "reads":
        problems.append("a read's effect must be 'reads'")
    if spec.mode == "act" and spec.effect == "reads":
        problems.append("an act must say what it changes")
    if spec.mode == "act" and spec.repeat is None:
        problems.append("an act must say what a repeat does (`repeat`)")
    if spec.mode == "read" and spec.repeat is not None:
        problems.append("a read has no `repeat`: reading twice is always safe")
    if spec.completion.when == "later" and not spec.completion.follow:
        problems.append("completion is 'later' but names nothing to follow")
    return problems


def _check_output(spec: OperationSpec, request_fields: set[str]) -> list[str]:
    problems: list[str] = []
    # The summary and `use_when` become the MCP tool's description, which never names the command
    # line (R-01-46): an agent reads it over MCP, where no `missionctl` is involved.
    if any(_COMMAND_LINE in text for text in (spec.summary, spec.use_when or "")):
        problems.append(f"the summary or use_when names {_COMMAND_LINE}, which MCP never shows")
    if spec.render is None:
        problems.append("no renderer (every reply is rendered for CLI and MCP)")
    for name in sorted(request_fields):
        if name not in spec.field_notes:
            problems.append(f"request field `{name}` has no field note")
    for noted in spec.field_notes:
        if noted not in request_fields:
            problems.append(f"field_notes names {noted}, not a request field")
    return problems


def _check_bounds(spec: OperationSpec, request_fields: set[str]) -> list[str]:
    problems: list[str] = []
    for bound in spec.bounded_by:
        if bound not in request_fields:
            problems.append(f"bounded_by names {bound}, not a request field")
    if spec.bounded_by and spec.paging is None:
        problems.append("a bounded read must say how it is continued (`paging`)")
    return problems


def _literal_values(field_type: object) -> tuple[object, ...] | None:
    """The values a `Literal` field allows, through `X | None`; None for any other type."""
    if get_origin(field_type) is Literal:
        return get_args(field_type)
    if get_origin(field_type) in (typing.Union, types.UnionType):
        for member in get_args(field_type):
            values = _literal_values(member)
            if values is not None:
                return values
    return None


def _base_type(field_type: object) -> object:
    """A field's type with `NewType` and `X | None` peeled off, and a generic's origin."""
    while isinstance(field_type, typing.NewType):
        field_type = field_type.__supertype__
    if get_origin(field_type) in (typing.Union, types.UnionType):
        others = [member for member in get_args(field_type) if member is not type(None)]
        if len(others) == 1:
            return _base_type(others[0])
    return get_origin(field_type) or field_type


def _fits(rule: Constraint, field_type: object) -> bool:
    """Whether a limit can hold a value of the field's type (a Range on a text never can)."""
    base = _base_type(field_type)
    if isinstance(rule, Range):
        return base is int
    if isinstance(rule, Pattern):
        return base is str
    if isinstance(rule, Length):
        return base in ((tuple, frozenset) if rule.unit == "items" else (str,))
    return True


def _check_constraints(spec: OperationSpec) -> list[str]:
    """Every limit names a request field it can hold; a fixed list only narrows a field's values."""
    problems: list[str] = []
    for path, rules in spec.constraints.items():
        field_type = field_type_at(spec.request, path)
        if field_type is None:
            problems.append(f"constraints name {path}, not a request field")
            continue
        allowed = _literal_values(field_type)
        for rule in rules:
            if not _fits(rule, field_type):
                problems.append(f"{path} cannot hold {type(rule).__name__}: it is not of that type")
            if isinstance(rule, GivenWith) and ("." in path or "." in rule.other):
                problems.append(f"{path} is given with {rule.other}: both must be top-level fields")
            if isinstance(rule, GivenWith) and not field_exists(spec.request, rule.other):
                problems.append(f"{path} is given with {rule.other}, not a request field")
            if isinstance(rule, OneOf) and allowed is not None:
                outside = [value for value in rule.values if value not in allowed]
                if outside:
                    problems.append(f"{path} lists values its type does not allow: {outside}")
    return problems


def _has_field(request: type, path: str) -> bool:
    current: object = request
    for part in path.split("."):
        if not isinstance(current, type) or not is_dataclass(current):
            return False
        hints = get_type_hints(current)
        if part not in hints:
            return False
        current = hints[part]
    return True


def _store_path(store: str) -> str | None:
    folder, _, name = store.partition(".")
    if folder not in ("functions", "reads", "internal") or not re.fullmatch(
        r"[a-z][a-z0-9_]*", name
    ):
        return None
    return f"packages/mission-control-db-contract/{folder}/{name}.sql"


def _check_resources(spec: OperationSpec, file_exists: Callable[[str], bool] | None) -> list[str]:
    problems: list[str] = []
    if spec.resource is not None and not _has_field(spec.request, spec.resource[1]):
        problems.append(f"resource names the field {spec.resource[1]}, not a request field")
    if spec.status == "planned" and not spec.planned_stores:
        problems.append("a planned operation must name the contract function it waits for")
    if file_exists is not None:
        for store in spec.stores:
            path = _store_path(store)
            if path is None or not file_exists(path):
                problems.append(f"stores names a missing contract file: {store}")
        for store in spec.planned_stores:
            path = _store_path(store)
            if path is None or file_exists(path):
                problems.append(f"planned_stores must name an unimplemented contract file: {store}")
    return problems


def _check_examples(
    spec: OperationSpec,
    request_fields: set[str],
    codes: Collection[str],
    file_exists: Callable[[str], bool] | None,
) -> list[str]:
    problems: list[str] = []
    agent_tool = "agent" in spec.callers and "mcp" in spec.surfaces
    if agent_tool and not spec.examples:
        problems.append("an operation on an agent's tool list needs at least one example")
    for example in spec.examples:
        for key in example.request:
            if key not in request_fields:
                problems.append(f"example {example.title!r} sends {key}, not a request field")
        if example.expect != "reply" and example.expect not in codes:
            problems.append(f"example {example.title!r} expects unknown code {example.expect}")
        if (
            example.document is not None
            and file_exists is not None
            and not file_exists(example.document)
        ):
            problems.append(f"example {example.title!r} names a document that does not exist")
    return problems


def check_domain(
    domain: Domain,
    codes: Collection[str],
    *,
    file_exists: Callable[[str], bool] | None = None,
) -> list[str]:
    """Every problem with one domain's specs, as `<domain>/<spec>: <what is wrong>` lines.

    Args:
        domain: the domain to check.
        codes: every registered refusal code (`compiler_code_facts`).
        file_exists: says whether a repository path is a file. Given by `./dev docs`
            (`tools/dev/registry_snapshot.py`); not given in the API process, which need not
            hold the contract package's SQL. Without it the rules that read files are skipped.

    Returns:
        One line per problem; empty when the domain passes.
    """
    problems: list[str] = []
    methods = {
        name
        for name, method in inspect.getmembers(domain.handlers, inspect.iscoroutinefunction)
        if not name.startswith("_")
    }
    names = {spec.name for spec in domain.specs}
    if domain.error_types and domain.to_refusal is None:
        problems.append(f"{domain.name}: expected exceptions need a refusal mapper")
    for spec in domain.specs:
        if not is_dataclass(spec.request):
            problems.append(f"{domain.name}/{spec.name}: request must be a dataclass")
            continue
        request_fields = {field.name for field in fields(spec.request)}
        findings = (
            *_check_identity(domain, spec, methods),
            *_check_errors(spec, codes),
            *_check_needs(spec),
            *_check_behaviour(spec),
            *_check_output(spec, request_fields),
            *_check_bounds(spec, request_fields),
            *_check_constraints(spec),
            *_check_resources(spec, file_exists),
            *_check_examples(spec, request_fields, codes, file_exists),
        )
        problems.extend(f"{domain.name}/{spec.name}: {finding}" for finding in findings)
    for extra in sorted(methods - names):
        problems.append(f"{domain.name}: handler method {extra} has no spec")
    for extra in sorted(set(domain.services) - names):
        problems.append(f"{domain.name}: service mapping {extra} has no spec")
    return problems


def _check_profile(profile: ToolProfile, by_domain: Mapping[str, Domain]) -> list[str]:
    problems: list[str] = []
    for domain_name, wanted in profile.domains.items():
        domain = by_domain.get(domain_name)
        if domain is None:
            problems.append(f"names the domain {domain_name}, which does not exist")
            continue
        if wanted == "*":
            continue
        if not wanted:
            problems.append(f"lists no operation of {domain_name}; leave the domain out")
        specs = {spec.name: spec for spec in domain.specs if spec.status != "planned"}
        for name in wanted:
            spec = specs.get(name)
            if spec is None:
                problems.append(f"names {name}, not a published operation of {domain_name}")
            elif "mcp" not in spec.surfaces:
                problems.append(f"names {name}, which is not on MCP")
            elif "agent" not in spec.callers:
                problems.append(f"names {name}, which an agent may not call")
    return problems


def check_profiles(profiles: Mapping[str, ToolProfile], domains: Sequence[Domain]) -> list[str]:
    """Every problem with the agent tool profiles, as `profile <name>: <what is wrong>` lines.

    Each profile is held to the specs as they are, so a later unit that adds an operation to a
    domain or a name to a profile needs no change here: every domain a profile names exists, and
    every operation it lists is a published operation of that domain, on MCP, that an agent may
    call.

    Args:
        profiles: the profiles by name (`application.domains.PROFILES`).
        domains: every domain the registry publishes.

    Returns:
        One line per problem; empty when every profile passes.
    """
    by_domain = {domain.name: domain for domain in domains}
    problems: list[str] = []
    for key, profile in profiles.items():
        if key != profile.name:
            problems.append(f"profile {key}: is filed under another name than its own")
        problems.extend(
            f"profile {key}: {problem}" for problem in _check_profile(profile, by_domain)
        )
    return problems
