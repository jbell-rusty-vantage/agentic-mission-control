"""Validate operation specs and publish the bindings the API and snapshot tool share.

Every operation is published under its spec's name, with its domain's title as owner and its
domain's name as MCP group (U16). The snapshot also carries each agent tool profile expanded to
operation names (`profile_operations`, U18). Also the list read from the specs:
`signed_operations` (the acts a person signs on a page).
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import cast

from mission_control.domain.engine.compiler import CompilerRegistries
from mission_control.domain.surface.constraints import (
    Constraint,
    constraints_of,
)
from mission_control.domain.surface.edge_types import (
    EntryFacts,
    Handler,
    RegistryError,
    RegistrySnapshot,
    ToolGroup,
)
from mission_control.domain.surface.operation_registry import OperationRegistry, compiler_code_facts
from mission_control.domain.surface.operation_rules import check_domain, check_profiles
from mission_control.domain.surface.operation_spec import Domain, OperationSpec, ToolProfile
from mission_control.release import RELEASE


class SpecError(RegistryError):
    """Report all the declaration errors found before binding operations."""

    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__("bad_spec", "\n".join(problems))


@dataclass(frozen=True, kw_only=True)
class BoundOperation:
    """One operation as the API serves it, with the same facts the snapshot publishes.

    The refusal list combines the domain's codes with the edge's; `own_refuses` is the domain's
    part alone, which the dispatcher holds a handler's refusals to. `constraints` are the limits
    `parse_checked` holds a request to. A publication-only binding has no handler.
    """

    spec: OperationSpec
    domain: Domain
    facts: EntryFacts
    refuses: tuple[str, ...]
    own_refuses: tuple[str, ...]
    constraints: Mapping[str, tuple[Constraint, ...]]
    handler: Handler | None

    @property
    def name(self) -> str:
        """Return the name callers and the database use: the spec's."""
        return self.spec.name


@dataclass(frozen=True)
class Operations:
    """The operations keyed by published name and the snapshot of their facts."""

    by_name: Mapping[str, BoundOperation]
    snapshot: RegistrySnapshot


def signed_operations(domains: Sequence[Domain]) -> frozenset[str]:
    """Return the published names of the acts an agent may stage for a person to sign.

    Include mandatory and optional ceremonies declared by the operation owner.

    Args:
        domains: The groups of specs to read.

    Returns:
        Names of the operations that accept a page signature.
    """
    return frozenset(
        spec.name
        for domain in domains
        for spec in domain.specs
        if spec.signed_on_page
        or (
            spec.optional_page_signature
            and spec.person_only
            and spec.mode == "act"
            and "page" in spec.surfaces
        )
    )


def mcp_group(spec: OperationSpec, domain: Domain) -> ToolGroup | None:
    """Return the MCP tool group of an operation: its domain's name, or None for no tool."""
    return cast(ToolGroup, domain.name) if "mcp" in spec.surfaces else None


def profile_operations(
    profile: ToolProfile, operations: Mapping[str, BoundOperation]
) -> tuple[str, ...]:
    """List the operations a tool profile holds: on MCP, callable by an agent, in a domain it names.

    A domain the profile gives as "*" holds every such operation of the domain, so an operation
    added to the domain later joins the profile; a domain given as names holds those alone.

    Args:
        profile: The profile to expand.
        operations: The published operations, by name.

    Returns:
        The names the profile holds, sorted: the grant the installer writes for it.
    """
    held = []
    for name, operation in operations.items():
        wanted = profile.domains.get(operation.domain.name)
        if wanted is None or "mcp" not in operation.spec.surfaces:
            continue
        if "agent" in operation.spec.callers and (wanted == "*" or name in wanted):
            held.append(name)
    return tuple(sorted(held))


def edge_refusals(spec: OperationSpec) -> tuple[str, ...]:
    """List the edge refusals a call to this operation may receive."""
    codes = ["UNAUTHENTICATED", "KIND_NOT_ALLOWED", "REQUEST_INVALID"]
    needs = {need for needed in (spec.needs, *spec.needs_by_kind.values()) for need in needed}
    if spec.person_only or needs & {"owner", "self"}:
        codes.append("PERSON_ONLY")
    if "fresh_passkey" in needs:
        codes.append("CONFIRMATION_REQUIRED")
    if spec.mode == "act":
        codes.append("CLIENT_CONTRACT_CHANGED")
    codes.extend(("STORE_UNAVAILABLE", "SERVICE_UNAVAILABLE", "INTERNAL_ERROR"))
    return tuple(codes)


def materialize(
    domains: Sequence[Domain],
    registries: CompilerRegistries,
    handlers: Mapping[str, object] | None = None,
    *,
    profiles: Mapping[str, ToolProfile] = MappingProxyType({}),
    file_exists: Callable[[str], bool] | None = None,
    release: str = RELEASE,
) -> Operations:
    """Check the domains and the tool profiles, publish their facts and bind their handlers.

    Args:
        domains: The groups of specs to publish.
        registries: Compiler registries that own the refusal facts.
        handlers: Handler objects by domain. Omit them to publish facts alone.
        profiles: The agent tool profiles, by name (`application.domains.PROFILES`); the snapshot
            publishes each expanded to operation names. Omit them to publish none.
        file_exists: Optional repository path check during offline publication.
        release: Version printed in the snapshot.

    Returns:
        The published snapshot and the operations whose facts it contains.

    Raises:
        SpecError: One or more declarations are invalid.
        RegistryError: A published entry or code breaks a registry rule.
    """
    code_facts = compiler_code_facts(registries)
    codes = {facts.code for facts in code_facts}
    problems = [
        problem
        for domain in domains
        for problem in check_domain(domain, codes, file_exists=file_exists)
    ]
    problems.extend(check_profiles(profiles, domains))
    if problems:
        raise SpecError(problems)

    declarations = [
        (domain, spec) for domain in domains for spec in domain.specs if spec.status != "planned"
    ]
    registry = OperationRegistry()
    for domain, spec in declarations:
        registry.register(spec, owner=domain.title, group=mcp_group(spec, domain))
    snapshot = registry.snapshot(release, code_facts)
    compiler_family = tuple(
        code for code, facts in snapshot.codes.items() if facts.owner[:1].isdigit()
    )
    by_name = {
        spec.name: _bind_operation(domain, spec, snapshot, compiler_family, handlers)
        for domain, spec in declarations
    }
    expanded = {name: profile_operations(profile, by_name) for name, profile in profiles.items()}
    snapshot = replace(snapshot, profiles=MappingProxyType(expanded))
    return Operations(by_name=MappingProxyType(by_name), snapshot=snapshot)


def _bind_operation(
    domain: Domain,
    spec: OperationSpec,
    snapshot: RegistrySnapshot,
    compiler_family: tuple[str, ...],
    handlers: Mapping[str, object] | None,
) -> BoundOperation:
    own_codes = (*spec.refuses, *compiler_family) if spec.refuses_compile else spec.refuses
    return BoundOperation(
        spec=spec,
        domain=domain,
        facts=snapshot.entries[spec.name],
        refuses=tuple(dict.fromkeys((*own_codes, *edge_refusals(spec)))),
        own_refuses=tuple(dict.fromkeys(own_codes)),
        constraints=MappingProxyType(constraints_of(spec.request, spec.constraints)),
        handler=getattr(handlers[domain.name], spec.name) if handlers is not None else None,
    )
