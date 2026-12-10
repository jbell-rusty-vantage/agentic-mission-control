"""Build registry entries from checked specs for the API and the snapshot tool.

The API binds handler methods. Offline callers receive the same facts without live services.
"""

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass

from mission_control.domain.surface.edge_types import (
    CallContext,
    Handler,
    OperationEntry,
    Refusal,
    RegistryError,
)
from mission_control.domain.surface.operation_rules import check_domain
from mission_control.domain.surface.operation_spec import Domain, OperationSpec


class SpecError(RegistryError):
    """One or more specs break their rules; the message lists every problem.

    A RegistryError with the reason `bad_spec`, so the API process's existing
    `except RegistryError` (around its `compose_registry` call) refuses to start with it, as
    for an entry today.
    """

    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__("bad_spec", "\n".join(problems))


@dataclass(frozen=True)
class MappedHandler:
    """A handler method whose domain's expected exceptions come back as refusals.

    The one place a domain's `error_types` are turned into refusals with its `to_refusal`, until
    U10 gives the dispatcher a `_run_handler` step that does it and deletes this class. Any other
    exception passes through to the dispatcher, which maps it as a fault, as today.
    """

    method: Handler
    error_types: tuple[type[Exception], ...]
    to_refusal: Callable[[Exception], Refusal | tuple[Refusal, ...]]

    async def __call__(self, call: CallContext, request: object) -> object:
        try:
            return await self.method(call, request)
        except self.error_types as error:
            return self.to_refusal(error)


def published_name(spec: OperationSpec) -> str:
    """Return the operation name clients use before the rename.

    Args:
        spec: Operation declaration with an optional current wire name.

    Returns:
        The current wire name when present, otherwise the spec name.
    """
    return spec.today if spec.today is not None else spec.name


def to_entry(spec: OperationSpec, domain: Domain, handler: Handler) -> OperationEntry:
    """Build a registry entry with the facts current clients expect.

    Args:
        spec: Declaration whose request and reply types define the contract.
        domain: Owning domain, used to identify invalid declarations.
        handler: Method to dispatch, or the placeholder used by offline publication.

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
        handler=handler,
        local=spec.local,
    )


def materialize(
    domains: Sequence[Domain],
    codes: Collection[str],
    handlers: Mapping[str, object] | None = None,
    *,
    file_exists: Callable[[str], bool] | None = None,
) -> tuple[OperationEntry, ...]:
    """Check every domain's specs, then make one of today's OperationEntry per spec.

    Args:
        domains: `DOMAINS`, in order.
        codes: every registered refusal code.
        handlers: the domain's name -> its built handler object (the API process). Left out
            (`./dev docs`, the snapshot), each entry gets a handler that raises if called.
        file_exists: passed to `check_domain`.

    Returns:
        Today's entries, ready for today's OperationRegistry, beside the factories not moved yet.

    Raises:
        SpecError: when any spec breaks a rule; every problem is in the message.
    """

    problems = [
        problem
        for domain in domains
        for problem in check_domain(domain, codes, file_exists=file_exists)
    ]
    if problems:
        raise SpecError(problems)
    entries: list[OperationEntry] = []
    for domain in domains:
        for spec in domain.specs:
            if spec.status == "planned":
                continue
            handler: Handler = _no_handler
            if handlers is not None:
                handler = getattr(handlers[domain.name], spec.name)
                if domain.error_types and domain.to_refusal is not None:
                    handler = MappedHandler(handler, domain.error_types, domain.to_refusal)
            entries.append(to_entry(spec, domain, handler))
    return tuple(entries)


async def _no_handler(call: CallContext, request: object) -> object:
    raise RuntimeError("no handler is bound: a snapshot is made from the specs alone")
