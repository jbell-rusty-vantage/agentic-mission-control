"""The types of the edge (01, 7.2): what an entry declares, what a call carries, what comes back.

Every type of 01's 7.2 is declared here, in the domain layer, so that the registry imports nothing
from a later layer; the two faults alone are the application layer's
(`application/ports/faults.py`).
`Refusal`, `Remedy` and `Edit` come from the compiler (03, 5.9; FV-D56).
`LocalOperation` (01, 7.6) is here too, because `local_operations.py` imports nothing outside the
domain layer.

Pure: no connection, no clock.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Literal, NewType
from uuid import UUID

from mission_control.domain.engine.canonical_json import Hash as Hash
from mission_control.domain.engine.compiler.findings import Edit as Edit
from mission_control.domain.engine.compiler.findings import Refusal as Refusal
from mission_control.domain.engine.compiler.findings import Remedy as Remedy
from mission_control.domain.json_value import JsonValue as JsonValue

if TYPE_CHECKING:  # constraints.py builds schemas with schema_shape, which imports this module
    from mission_control.domain.surface.constraints import Constraint

PrincipalKind = Literal["person", "agent", "run", "service"]  # FV-D134 PG-1
OperationMode = Literal["read", "act"]  # SD-172
Transport = Literal["api", "mcp", "socketio", "page"]  # how a call arrived
Surface = Literal["api", "mcp", "cli", "socketio", "sdk", "page"]  # what is generated for an entry
ToolGroup = Literal["find_and_author", "launch_and_watch", "steer", "points_and_forks", "people"]
ProcessName = Literal["api", "scheduler", "work", "ingress", "exit"]
FailureKind = Literal["passing", "fixable", "needs_person"]  # FV-D56; the same type as 03's

TenantId = NewType("TenantId", UUID)
PrincipalId = NewType("PrincipalId", UUID)


@dataclass(frozen=True)
class Actor:
    principal: PrincipalId  # names a principal row (SD-150)
    kind: PrincipalKind  # read from that row (SD-135)


@dataclass(frozen=True)
class Authority:
    """Read the verified grant while preserving the original mapping for audit.

    The owner grant is held by every unscoped principal. A scoped grant names
    the operations its principal may perform.
    """

    grant: Literal["owner", "scoped"] | None
    operations: tuple[str, ...]

    @classmethod
    def read(cls, authority: Mapping[str, JsonValue]) -> Authority:
        """Interpret the grant and its list of allowed operation names."""
        grant = authority.get("grant")
        names = authority.get("operations")
        operations = (
            tuple(name for name in names if isinstance(name, str))
            if isinstance(names, list)
            else ()
        )
        match grant:
            case "owner":
                return cls(grant="owner", operations=operations)
            case "scoped":
                return cls(grant="scoped", operations=operations)
            case _:
                return cls(grant=None, operations=operations)

    @property
    def is_scoped(self) -> bool:
        """Whether the grant limits this principal to named operations."""
        return self.grant == "scoped"

    @property
    def is_owner(self) -> bool:
        """Whether this call carries the owner's grant."""
        return self.grant == "owner"

    def allows(self, operation: str) -> bool:
        """Check the allowlist when the principal holds a scoped grant."""
        return not self.is_scoped or operation in self.operations


@dataclass(frozen=True)
class CallContext:
    """What a handler is told about the call. Only the Request verifier builds one (R-01-53)."""

    tenant: TenantId  # from the caller's principal row, never from the request
    application: str  # the tenant's application (01, section 8, `tenant`)
    subject: PrincipalId  # the person the act is for; set once by the verifier (SD-136)
    actor_chain: tuple[Actor, ...]  # outermost first; at least one; the last one is the caller
    authority: Mapping[str, JsonValue]  # what let the call through; its forms are 22's and 04's
    request_id: str
    transport: Transport
    client_release: str | None  # what the client stated; None when it stated nothing
    # The published name of the operation this call runs, set by the dispatcher from the registry,
    # never by the caller. None for a call that runs no operation (tools/list, connect, a page
    # ceremony before it dispatches). Last, with its default, so positional builders still work.
    operation: str | None = None

    def for_operation(self, name: str) -> CallContext:
        """Return this call, running the operation published as `name`.

        Called by the dispatcher once it has found the operation and checked the caller, and by
        a page that authenticates for one operation and then calls that operation's service.

        Args:
            name: The operation's published name.

        Returns:
            A copy of this call that carries the name.
        """
        return replace(self, operation=name)

    def operation_name(self) -> str:
        """Return the published name of the operation this call runs.

        Every audited write and every refusal below the dispatcher reads the name here, never
        from a literal.

        Returns:
            The name the dispatcher set.

        Raises:
            ValueError: The call runs no operation. An audited write reached that way is a defect,
                and the dispatcher answers it INTERNAL_ERROR.
        """
        if self.operation is None:
            raise ValueError("This call runs no operation, so it names none")
        return self.operation

    @property
    def authority_reader(self) -> Authority:
        """Read this call's verified authority without altering its audit value."""
        return Authority.read(self.authority)

    @property
    def catalog_viewer(self) -> PrincipalId:
        """A scoped agent reads its own view. Other callers read the subject's view."""
        if self.authority_reader.is_scoped:
            return self.actor_chain[-1].principal
        return self.subject

    @property
    def record_reader(self) -> PrincipalId:
        """Whose read rights a record read uses: as for the catalog, an unscoped delegated agent
        reads what its subject may read (a derived grant never widens, SD-138); a scoped agent
        reads only as itself (2026-12-10: the coordinator could not read the run it launched)."""
        return self.catalog_viewer


# 01's mark for a secret field (10, 7.12): a request field `missionctl` reads from standard input
# or a file, never from an argument, and never echoes; published as a write-only string.
SecretText = NewType("SecretText", str)

# (call, request) -> reply | Refusal | tuple[Refusal, ...]
Handler = Callable[[CallContext, Any], Awaitable[Any]]
# (request) -> reply | Refusal | tuple[Refusal, ...]; pure
LocalHandler = Callable[[Any], Any]


@dataclass(frozen=True)
class OperationEntry:
    """One operation, as the specification that owns it writes it (01, 5.1); A1 holds it."""

    name: str  # one to four words of `[a-z][a-z0-9]*` joined by `_`; at most 40 characters
    mode: OperationMode
    principals: frozenset[PrincipalKind]  # not empty
    person_only: bool
    features: tuple[str, ...]  # feature card keys; not empty
    owner: str  # the canon name of the module that owns the handler
    request: type  # a frozen dataclass; its fields are the operation's fields
    reply: type  # a frozen dataclass
    summary: str  # one to 500 characters, one line; facts only
    group: ToolGroup | None  # None exactly when "mcp" is not in `surfaces`
    surfaces: frozenset[Surface]  # no default: an entry states them; `sdk` is refused until step 13
    document_field: str | None  # the one request field, of type `bytes`, that is a document
    local: LocalHandler | None = None  # set only for a read that needs no server (R-01-49)
    # The limits on request values, by field path, from the spec (`to_entry`); the registry
    # writes them into the published request schema. Until the rename (U16) facts come from here.
    constraints: Mapping[str, tuple[Constraint, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class EntryFacts:
    """An entry without its handlers: what is published and hashed (01, 5.6)."""

    name: str
    mode: OperationMode
    principals: tuple[PrincipalKind, ...]  # sorted
    person_only: bool  # published under the key `personOnly` (FV-D134 PG-52)
    features: tuple[str, ...]  # sorted
    owner: str
    request_schema: Mapping[str, JsonValue]  # shape(entry.request)
    reply_schema: Mapping[str, JsonValue]  # shape(entry.reply)
    summary: str
    group: ToolGroup | None
    surfaces: tuple[Surface, ...]  # sorted
    document_field: str | None
    local: bool
    contract_hash: Hash


@dataclass(frozen=True)
class CodeFacts:
    """One refusal code, as a surface needs it (01, 5.6)."""

    code: str
    owner: str  # the canon name of the module that returns it
    kind: FailureKind
    retry_safe: bool
    status: int  # the API's HTTP status
    exit: int  # `missionctl`'s exit status
    meaning: str  # one sentence: what the code means
    remedy: str  # one sentence: what to change


@dataclass(frozen=True)
class RegistrySnapshot:
    release: str
    entries: Mapping[str, EntryFacts]  # by name
    codes: Mapping[str, CodeFacts]  # by code
    registry_hash: Hash  # over the canonical JSON of `entries` and `codes`


@dataclass(frozen=True)
class Presented:
    """What a binder hands the dispatcher, before anything is trusted (01, 5.3)."""

    token: str | None  # the bearer credential, or None
    transport: Transport
    client_release: str | None
    request_id: str | None
    asserted: UUID | None = None
    page_binding: str | None = None


@dataclass(frozen=True)
class DispatchResult:
    """What the dispatcher hands back; exactly one of the reply and the refusals is set."""

    request_id: str
    reply: Any | None
    refusals: tuple[Refusal, ...]  # empty when `reply` is set


@dataclass(frozen=True)
class LocalOperation:
    """All that `missionctl` holds of an operation with a local handler (01, 7.6)."""

    name: str
    request: type
    document_field: str | None
    local: LocalHandler


class RegistryError(Exception):
    """An entry or snapshot that fails a registry rule.

    The reason identifies the rule. The name identifies the entry when one is known.

    Spec: A1 and A2.
    """

    def __init__(self, reason: str, name: str | None = None) -> None:
        super().__init__(reason if name is None else f"{reason}: {name}")
        self.reason = reason
        self.name = name


class Refused(Exception):
    """Carry expected service or dispatcher refusals in their original order."""

    def __init__(self, *refusals: Refusal) -> None:
        if not refusals:
            raise ValueError("Refused carries at least one refusal")
        super().__init__(", ".join(refusal.code for refusal in refusals))
        self.refusals = refusals
