"""Request and reply contracts for the six catalog operations."""

from dataclasses import dataclass

REPLY_BUDGETS = (2_000, 8_000, 32_000)
PAGE_SIZES = (10, 25, 100)


@dataclass(frozen=True)
class PutItemRequest:
    document: bytes


@dataclass(frozen=True)
class PutItemReply:
    ref: str
    hash: str
    generation: str
    created: bool


@dataclass(frozen=True)
class ItemRefRequest:
    ref: str


@dataclass(frozen=True)
class ItemStateReply:
    ref: str
    state: str
    generation: str
    changed: bool


@dataclass(frozen=True)
class ApproveDefinitionsRequest:
    ref: str


@dataclass(frozen=True)
class ApproveDefinitionsReply:
    ref: str
    definitions_hash: str
    generation: str
    changed: bool


@dataclass(frozen=True)
class ShowItemRequest:
    ref: str
    budget: int = 8000


@dataclass(frozen=True)
class ShowItemReply:
    ref: str
    exact: str
    hash: str
    state: str
    admitted: bool
    runnable: bool
    granted: bool
    generation: str
    definitions_hash: str | None
    tools: tuple[str, ...]

    tools_omitted: int
    body: str
    characters: int
    omitted: int


@dataclass(frozen=True)
class ListItemsRequest:
    kind: str | None = None
    state: str | None = None
    after: str | None = None
    limit: int = 25


@dataclass(frozen=True)
class ItemLine:
    ref: str
    state: str
    admitted: bool
    runnable: bool
    newest: bool


@dataclass(frozen=True)
class ListItemsReply:
    lines: tuple[ItemLine, ...]
    returned: int
    more: bool
    next: str | None
