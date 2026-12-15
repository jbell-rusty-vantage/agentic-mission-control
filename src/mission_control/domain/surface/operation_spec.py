"""Describe operation contracts and the domains that publish them.

Domain surfaces declare these values without building services. The registry validates them
before binding handlers, and publication tools can read the same declarations offline.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from mission_control.domain.surface.constraints import Constraint
from mission_control.domain.surface.edge_types import (
    Effect,
    JsonValue,
    LocalHandler,
    OperationMode,
    PrincipalKind,
    Refusal,
    Surface,
)

# A condition on WHO is calling, beyond the caller's kind. The dispatcher checks every one before
# the handler runs, so no service checks the caller by hand (U14, U23):
#   owner          - the tenant's owner (PERSON_ONLY, reason `not_tenant_owner`)
#   self           - a person acting directly as themself, with no agent in between
#                    (PERSON_ONLY, reason `not_self`)
#   fresh_passkey  - a person on the browser page who has just confirmed this exact act with a
#                    passkey (CONFIRMATION_REQUIRED)
#   self_outside_production - beside `fresh_passkey` only: on an installation not marked for
#                    production, a person acting as themself over the API meets it too. Until
#                    step 3's sign-in page exists, no money policy could be set anywhere
#                    without it (FV-D268, 2026-12-10).
Need = Literal["owner", "fresh_passkey", "self", "self_outside_production"]

# Another system an operation reaches besides Postgres.
Service = Literal["custody", "temporal", "remote_mcp", "notebook", "provider_table", "filesystem"]

# The launch start's published name, spelled here once and read by its spec: the work process
# audits a covered child's start under it, and the engine imports no spec (`imports.engine_door`).
LAUNCH_START_NAME = "launch_start"


@dataclass(frozen=True)
class Rendered:
    """A short reply for CLI and MCP, followed by details and suggested next calls."""

    headline: str
    lines: tuple[str, ...] = ()
    next: tuple[str, ...] = ()


@dataclass(frozen=True)
class Example:
    """A worked call for the documentation, reply preview and acceptance walk.

    The request carries wire values. A document path supplies the bytes for a document field.
    The optional `reply` builds the example's typed reply, with keyword arguments, so documentation
    can render the example offline. It is built on demand, not at import: when a reply type loses
    a field, the domain modules still import and the release cut reports the lost field
    (`surfaces.reads`); `tests/checks/test_example_replies.py` then names the stale example.
    """

    title: str
    request: Mapping[str, JsonValue]
    expect: str = "reply"
    reply: Callable[[], object] | None = None
    document: str | None = None
    offline: bool = False
    after: tuple[str, ...] = ()
    caller: Literal["agent", "person", "owner"] | None = None


@dataclass(frozen=True)
class Repeat:
    """Explain how callers can repeat an act and what the second call returns.

    Repeats can match by request ID, content or state. Derived IDs identify records shared
    by successive attempts. The verified flag records whether this behavior has been checked.
    """

    by: Literal["request_id", "content", "state"]
    returns: str
    derives: tuple[str, ...] = ()
    verified: bool = True


@dataclass(frozen=True)
class Completion:
    """Say when the result is ready and which operation can follow asynchronous work."""

    when: Literal["now", "later"] = "now"
    follow: tuple[str, ...] = ()
    says: str = ""


@dataclass(frozen=True)
class Paging:
    """Describe how callers continue a bounded reply.

    The kind distinguishes lists, text slices, character budgets and change feeds.
    The description names the fields clients send today.
    """

    kind: Literal["page", "slice", "budget", "feed"]
    today: str
    standard: bool = False


@dataclass(frozen=True)
class Page:
    """Where a list read stopped, and how to go on: pass `next` back as `after`.

    `returned` is how many items this page holds; `more` is True when another page exists, and
    then `next` is set.
    """

    next: str | None
    returned: int
    more: bool


@dataclass(frozen=True, kw_only=True)
class OperationSpec:
    """Declare the contract, behavior and examples for one operation."""

    # -- 1. Identity ---------------------------------------------------------------------------
    # `<domain>_<verb>` for the domain's main thing (catalog_put), `<domain>_<object>_<verb>` for
    # a part of the domain with several operations of its own (control_fork_prepare). The prefix
    # must be the domain the spec is declared in. The CLI command is the same words.
    name: str
    # A short human label: the MCP tool `title`, the docs heading, the CLI help line.
    title: str

    # -- 2. Contract (what a client sends and receives; hashed into the contract hash) ---------
    mode: OperationMode  # "read": changes nothing; "act": changes something, audited, idempotent
    request: type  # a frozen dataclass; its fields are the operation's fields
    reply: type  # a frozen dataclass; also the MCP tool's outputSchema
    document_field: str | None = None  # the one `bytes` request field that is a document

    # -- 3. Who may call it (enforced by the dispatcher before the handler runs) ---------------
    callers: frozenset[PrincipalKind]  # principal kinds, read from the caller's principal row
    person_only: bool = False  # a person must make this call themselves; agents never see it
    needs: tuple[Need, ...] = ()  # more conditions on the caller; see `Need` above
    # More needs for some values of the request's `kind` field, checked once the request is read:
    # `control_command` needs a fresh passkey for `raise_budget` alone.
    needs_by_kind: Mapping[str, tuple[Need, ...]] = field(default_factory=dict)
    # True when an agent may stage this act for a person (`access_request`) and the person then
    # confirms it on the browser page with a passkey. `signed_operations` (materialize.py)
    # generates the list of these acts from this flag.
    signed_on_page: bool = False
    # Permit an explicit passkey ceremony without removing existing person API access.
    optional_page_signature: bool = False

    # -- 4. Where it appears -------------------------------------------------------------------
    # api: HTTP (the CLI and SDK ride on it); cli: a `missionctl` command; mcp: an MCP tool;
    # page: a person's browser page. The MCP tool group is the domain, so there's no group field.
    surfaces: frozenset[Surface]

    # -- 5. Description (what an agent reads in the tool list; costs context tokens) -----------
    summary: str  # one line, facts only: what it does and returns
    use_when: str | None = None  # one line: when to pick this over its neighbours
    # Every request field needs a note explaining the value callers should send.
    # The generated surfaces use these notes after the rename.
    field_notes: Mapping[str, str] = field(default_factory=dict)
    # The limits on request values, by field path (`target.attempt` reaches a nested dataclass):
    # published in the request schema, and refused at the edge as REQUEST_INVALID before any
    # handler runs. A rule across fields or against stored state is a domain rule, not a limit.
    constraints: Mapping[str, tuple[Constraint, ...]] = field(default_factory=dict)

    # -- 6. Behaviour --------------------------------------------------------------------------
    effect: Effect
    # The request fields that bound the reply's size (SD-52: an agent's read states its bound).
    bounded_by: tuple[str, ...] = ()
    paging: Paging | None = None  # required when bounded_by is set

    # -- 7. Errors -----------------------------------------------------------------------------
    # The refusal codes THIS operation's own code can return. Edge codes such as REQUEST_INVALID
    # belong to the dispatcher. The registry refuses an unknown
    # code at publication. U14 also checks returned codes at dispatch.
    refuses: tuple[str, ...] = ()
    # True when the operation can also be refused with any finding of a compile (the compiler's
    # codes): the registry expands it to that whole family.
    refuses_compile: bool = False
    # True when a SUCCESSFUL reply carries compiler findings as data (workflow_validate): the
    # call worked, and the manifest is what has problems.
    reply_holds_findings: bool = False

    # -- 8. Output -----------------------------------------------------------------------------
    # Each renderer accepts its own concrete reply type.
    render: Callable[[Any], Rendered] | None = None
    examples: tuple[Example, ...] = ()

    # -- 9. What it touches --------------------------------------------------------------------
    # The thing the operation acts on, and the request field that names it: ("run", "run_id").
    # It makes "every operation about a run" a query, and tells a guard which row to authorize.
    resource: tuple[str, str] | None = None
    # The database contract functions and reads the operation calls, as `functions.<name>`,
    # `reads.<name>` or `internal.<name>`. Offline publication checks the corresponding files.
    stores: tuple[str, ...] = ()
    # Contract functions this design NEEDS and that do not exist yet. The build fails if one
    # appears in the package without being moved to `stores`.
    planned_stores: tuple[str, ...] = ()
    services: tuple[Service, ...] = ()  # other systems reached

    # -- 10. Repeats and completion (acts) -----------------------------------------------------
    repeat: Repeat | None = None  # required for an act
    completion: Completion = Completion()

    # -- 11. Offline ---------------------------------------------------------------------------
    # A pure function (request -> reply | Refusal) that `missionctl` may run with no server.
    local: LocalHandler | None = None

    # -- 12. Traceability ----------------------------------------------------------------------
    features: tuple[str, ...] = ()  # product feature-card keys (canon/cards.yaml); docs only
    # The operation's name before the rename of database contract 2.1.0 (U16). No longer
    # published: it feeds the upgrade's rename rows, the `operations` names rule and a search
    # from an old name (an audit row, a log) to its spec. None for a new operation.
    today: str | None = None
    status: Literal["today", "new", "planned"] = "today"  # planned: needs a DB contract change

    @property
    def domain(self) -> str:
        """Return the owning domain prefix."""
        return self.name.split("_", 1)[0]

    @property
    def verb(self) -> str:
        """Return the operation name within its domain."""
        return self.name.split("_", 1)[1]


@dataclass(frozen=True)
class Domain:
    """Describe a group of operations, its handler class and its service bindings.

    Each spec names a method on the handler class. The services table records the service
    method it calls. A domain may also declare the exceptions that its refusal mapper accepts.
    """

    name: str
    title: str
    question: str  # the one question this domain answers
    specs: tuple[OperationSpec, ...]
    handlers: type
    error_types: tuple[type[Exception], ...] = ()
    to_refusal: Callable[[Exception], Refusal | tuple[Refusal, ...]] | None = None
    services: Mapping[str, str] = field(default_factory=dict)
    merged: Mapping[str, str] = field(default_factory=dict)
    notes: tuple[str, ...] = ()


@dataclass(frozen=True, kw_only=True)
class ToolProfile:
    """What an agent's MCP tool list holds, for one role.

    `domains` names, for each domain, either "*" (every tool of the domain an agent may call) or
    the operations it holds. A profile becomes a grant only at install: the installer expands it
    to operation names (`materialize.profile_operations`) and writes them on the principal row,
    where scoped grants live. Nothing about profiles is stored. The build checks each profile's
    tool list against the ceilings (`surface_generator.check_ceilings`).

    Used by: application/domains.py (`PROFILES`), materialize, the installer's `--tool-profile`.
    Spec: plan SPEC §12; PROPOSAL decision 7.
    """

    name: str
    purpose: str  # one line: what an agent with this profile does
    domains: Mapping[str, Literal["*"] | tuple[str, ...]]
