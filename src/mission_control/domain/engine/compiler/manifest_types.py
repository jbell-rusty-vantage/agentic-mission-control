"""The manifest as declared: the types of 03's section 5 (5.1 to 5.8).

A declared object keeps what the author wrote and is never rewritten: `None` and an empty list mean
"not written", and an effective default is applied by the passes (A3, A4), never here. The keys
another specification owns are kept in `owned` and `kind_fields`, as their fragments validated them.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import ClassVar, Literal, NewType, get_args

from mission_control.domain.engine.expressions import FactType

Ref = NewType("Ref", str)  # `kind:id@version`, or the moving name `kind:id@latest` (7.6)
JsonPointer = NewType("JsonPointer", str)  # into a manifest: a manifest pointer (7.3)
Key = NewType("Key", str)  # the workflow, an input, a binding, an output: [a-z0-9][a-z0-9_-]{0,63}
CelKey = NewType("CelKey", str)  # a stage, a declared fact: [a-z][a-z0-9_]{0,63}, not a CEL word

Form = Literal["text", "structured", "file", "collection", "code_change", "receipt"]
InputForm = Literal["text", "structured", "file"]
GatedToolClass = Literal[
    "shell", "file_tools", "mcp_tools", "host_tools", "network", "computer_use"
]
Placement = Literal["inline", "file", "reference", "both"]
Severity = Literal["block", "warn"]
RouteMode = Literal["exclusive", "multi"]
JoinWord = Literal["all", "any", "first", "all_settled"]
Owned = Mapping[str, object]

# Each closed set once: the members of its Literal.
FORMS: tuple[str, ...] = get_args(Form)
INPUT_FORMS: tuple[str, ...] = get_args(InputForm)
GATED_TOOL_CLASSES: tuple[str, ...] = get_args(GatedToolClass)
PLACEMENTS: tuple[Placement, ...] = get_args(Placement)
SEVERITIES: tuple[str, ...] = get_args(Severity)
ROUTE_MODES: tuple[str, ...] = get_args(RouteMode)
JOIN_WORDS: tuple[str, ...] = get_args(JoinWord)
FACT_TYPES: tuple[str, ...] = get_args(FactType)


def split_ref(ref: str) -> tuple[str, str]:
    """A ref's `kind:id` and its version (`latest` for a moving name)."""
    name, _, version = ref.partition("@")
    return name, version


def drop_version(ref: str) -> str:
    """A ref's `kind:id`, with no version: one item, one provider."""
    return split_ref(ref)[0]


def read_key(address: str) -> str:
    """A stage's own key: the last part of its address."""
    return address.rsplit("/", 1)[-1]


KINDS = (
    "agent",
    "loop",
    "map",
    "subgraph",
    "call",
    "batch",
    "operator",
    "effect",
    "checkpoint",
    "wait",
    "knowledge",
)


@dataclass(frozen=True)
class TransferDecl:
    profile: Ref | None = None  # written `transfer.profile`


@dataclass(frozen=True)
class Environment:
    provider: Ref | None = None
    model: Ref | None = None
    sandbox: Owned | None = None
    capabilities: Owned | None = None
    approval_policy: Owned | None = None
    budget: Owned | None = None
    max_sessions: int | None = None  # the workflow's environment only


@dataclass(frozen=True)
class WorkflowInput:
    name: Key
    form: InputForm | None = None
    schema: Ref | None = None
    max_bytes: int | None = None
    from_: str | None = None  # written `from`; only `previous.<export>`
    required: bool | None = None
    owned: Owned = field(default_factory=dict)
    media_type: str | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )


@dataclass(frozen=True)
class NeedDecl:  # written `needs`
    fields: Sequence[str] = ()
    form: Form | None = None
    facts: Sequence[str] = ()
    max_bytes: int | None = None
    opened: bool | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    all_pages: bool | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    registered_by: str | None = field(
        default=None, metadata={"canonical_default": True, "omit_default": True}
    )
    sections: Sequence[str] = field(
        default=(), metadata={"canonical_default": True, "omit_default": True}
    )


@dataclass(frozen=True)
class StageInputBinding:
    name: Key
    from_: str | None = None  # written `from`
    from_any: Sequence[str] = ()
    collect: Sequence[str] = ()
    select: JsonPointer | None = None
    placement: Placement | None = None
    required: bool | None = None
    needs: NeedDecl | None = None
    owned: Owned = field(default_factory=dict)


@dataclass(frozen=True)
class CheckUse:
    use: Ref
    params: Mapping[str, object] | None = None
    severity: Severity | None = None


@dataclass(frozen=True)
class DeclaredFact:
    name: CelKey
    pointer: JsonPointer
    type: FactType


def content_type_ref(key: str) -> Ref:
    return Ref("content_type:" + key.replace(":", "__", 1))


@dataclass(frozen=True)
class OutputContract:
    name: Key
    profile: Ref | None = None
    form: Form | None = None
    schema: Ref | None = None
    media_type: str | None = None
    required: bool | None = None
    max_bytes: int | None = None
    checks: Sequence[CheckUse] | None = None
    digest: Owned | None = None
    facts: Sequence[DeclaredFact] | None = None
    requires: Sequence[Owned] | None = None
    content_type: str | None = field(default=None, metadata={"canonical_default": True})


@dataclass(frozen=True)
class Quorum:
    __manifest_key__: ClassVar[str] = "quorum"  # written `join: {quorum: {...}}` (A8)
    k: int
    cancel_rest: bool = False


@dataclass(frozen=True)
class Group:
    __manifest_key__: ClassVar[str] = "group"  # written `join: {group: {...}}` (A8)
    members: Sequence[CelKey]
    threshold: int
    subjects: Sequence[str]


JoinRule = JoinWord | Quorum | Group


@dataclass(frozen=True)
class RouteBranch:
    when: str
    release: Sequence[CelKey]


@dataclass(frozen=True)
class Route:
    mode: RouteMode
    branches: Sequence[RouteBranch]
    else_: Sequence[CelKey] = ()  # written `else`


OnOutcome = str | Mapping[str, str]  # written `fail` or `{route: <stage key>}`


@dataclass(frozen=True)
class StageDecl:
    key: CelKey
    kind: str
    title: str | None = None
    serves: Sequence[str] = ()
    inputs: Sequence[StageInputBinding] = ()
    outputs: Sequence[OutputContract] = ()
    after: Sequence[CelKey] = ()
    join: JoinRule | None = None
    when: str | None = None
    routes: Sequence[Route] = ()
    attempts: int | None = None
    on_reject: OnOutcome | None = None
    on_fail: OnOutcome | None = None
    environment: Environment | None = None
    kind_fields: Owned = field(default_factory=dict)
    owned: Owned = field(default_factory=dict)


@dataclass(frozen=True)
class Workflow:
    key: Key
    stages: Sequence[StageDecl]
    title: str | None = None
    inputs: Sequence[WorkflowInput] = ()
    environment: Environment | None = None
    transfer: TransferDecl | None = None
    fail_fast: bool | None = None
    gated_tool_classes: Sequence[GatedToolClass] = ()
    purpose: Literal["analysis"] | None = None
    owned: Owned = field(default_factory=dict)


@dataclass(frozen=True)
class Manifest:
    manifest_version: int
    workflow: Workflow
    links: Sequence[Owned] = ()


# 5.6's words of a binding's source, written once: `inputs.<name>`; a one-word source; and a
# selector before a dot (`carry.<name>`, `previous.<name>`). None is a stage key.
INPUTS_WORD = "inputs"
ONE_WORD_SOURCES = ("item", "knowledge", "records", "navigation")
SELECTOR_WORDS = ("carry", "previous")
SOURCE_WORDS = frozenset({INPUTS_WORD, *ONE_WORD_SOURCES, *SELECTOR_WORDS})
