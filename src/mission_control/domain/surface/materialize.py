"""Validate operation specs and publish the bindings the API and snapshot tool share.

Also the two names read from the specs: `published_name` (the wire name of one operation) and
`signed_operations` (the acts a person signs on a page).
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType

from mission_control.domain.engine.compiler import CompilerRegistries
from mission_control.domain.surface.constraints import (
    Constraint,
    constraints_of,
)
from mission_control.domain.surface.edge_types import (
    EntryFacts,
    Handler,
    OperationEntry,
    RegistryError,
    RegistrySnapshot,
)
from mission_control.domain.surface.operation_registry import OperationRegistry, compiler_code_facts
from mission_control.domain.surface.operation_rules import check_domain
from mission_control.domain.surface.operation_spec import Domain, OperationSpec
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
    def published_name(self) -> str:
        """Return the name callers and the database use."""
        return published_name(self.spec)


@dataclass(frozen=True)
class Operations:
    """The operations keyed by published name and the snapshot of their facts."""

    by_name: Mapping[str, BoundOperation]
    snapshot: RegistrySnapshot


def published_name(spec: OperationSpec) -> str:
    """Return the operation name clients use before the rename.

    Args:
        spec: Operation declaration with an optional current wire name.

    Returns:
        The current wire name when present, otherwise the spec name.
    """
    return spec.today if spec.today is not None else spec.name


def signed_operations(domains: Sequence[Domain]) -> frozenset[str]:
    """Return the published names of the acts an agent may stage for a person to sign.

    The list is each spec's `signed_on_page` flag, read here, so that it is never kept by hand.

    Args:
        domains: The groups of specs to read.

    Returns:
        The published name of every spec marked `signed_on_page`.
    """
    return frozenset(
        published_name(spec) for domain in domains for spec in domain.specs if spec.signed_on_page
    )


def to_entry(spec: OperationSpec, domain: Domain) -> OperationEntry:
    """Build a registry entry with the facts current clients expect.

    Args:
        spec: Declaration whose request and reply types define the contract.
        domain: Owning domain, used to identify invalid declarations.

    Returns:
        The entry to register under the published name.

    Raises:
        SpecError: The declaration lacks the facts needed before the rename.
    """
    today = spec.today_facts
    if today is None:
        raise SpecError([f"{domain.name}/{spec.name}: published facts required until the rename"])
    return OperationEntry(
        name=published_name(spec),
        mode=spec.mode,
        principals=spec.callers,
        person_only=spec.person_only,
        features=today.features if today.features is not None else spec.features,
        owner=today.owner,
        request=spec.request,
        reply=spec.reply,
        summary=today.summary,
        group=today.group,
        surfaces=today.surfaces if today.surfaces is not None else spec.surfaces,
        document_field=spec.document_field,
        local=spec.local,
        constraints=spec.constraints,
    )


def edge_refusals(spec: OperationSpec) -> tuple[str, ...]:
    """List the edge refusals a call to this operation may receive."""
    codes = ["UNAUTHENTICATED", "KIND_NOT_ALLOWED", "REQUEST_INVALID"]
    if spec.person_only or "owner" in spec.needs:
        codes.append("PERSON_ONLY")
    if spec.mode == "act":
        codes.append("CLIENT_CONTRACT_CHANGED")
    codes.extend(("STORE_UNAVAILABLE", "SERVICE_UNAVAILABLE", "INTERNAL_ERROR"))
    return tuple(codes)


def materialize(
    domains: Sequence[Domain],
    registries: CompilerRegistries,
    handlers: Mapping[str, object] | None = None,
    *,
    file_exists: Callable[[str], bool] | None = None,
    release: str = RELEASE,
) -> Operations:
    """Check the domains, publish their facts and bind their handlers.

    Args:
        domains: The groups of specs to publish.
        registries: Compiler registries that own the refusal facts.
        handlers: Handler objects by domain. Omit them to publish facts alone.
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
    if problems:
        raise SpecError(problems)

    declarations = [
        (domain, spec) for domain in domains for spec in domain.specs if spec.status != "planned"
    ]
    registry = OperationRegistry()
    for domain, spec in declarations:
        registry.register(to_entry(spec, domain))
    snapshot = registry.snapshot(release, code_facts)
    compiler_family = tuple(
        code for code, facts in snapshot.codes.items() if facts.owner[:1].isdigit()
    )
    by_name = {
        published_name(spec): _bind_operation(domain, spec, snapshot, compiler_family, handlers)
        for domain, spec in declarations
    }
    return Operations(by_name=MappingProxyType(by_name), snapshot=snapshot)


def _bind_operation(
    domain: Domain,
    spec: OperationSpec,
    snapshot: RegistrySnapshot,
    compiler_family: tuple[str, ...],
    handlers: Mapping[str, object] | None,
) -> BoundOperation:
    name = published_name(spec)
    own_codes = (*spec.refuses, *compiler_family) if spec.refuses_compile else spec.refuses
    return BoundOperation(
        spec=spec,
        domain=domain,
        facts=snapshot.entries[name],
        refuses=tuple(dict.fromkeys((*own_codes, *edge_refusals(spec)))),
        own_refuses=tuple(dict.fromkeys(own_codes)),
        constraints=MappingProxyType(constraints_of(spec.request, spec.constraints)),
        handler=getattr(handlers[domain.name], spec.name) if handlers is not None else None,
    )
