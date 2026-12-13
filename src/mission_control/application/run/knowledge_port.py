"""Workflow Knowledge Services calls carry references only. Only an adapter mints credentials."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from mission_control.domain.engine.canonical_json import Hash


@dataclass(frozen=True)
class KnowledgeOrigin:
    tenant: str
    application: str
    run: str
    address: str
    attempt: int
    plan: Hash
    purpose: str
    route: str
    generation: int = 1
    revision: str | None = None


@dataclass(frozen=True)
class KnowledgeCall:
    origin: KnowledgeOrigin
    action: str
    operation: str
    key: str
    payload: dict[str, Any]


class KnowledgeFailure(Exception):
    def __init__(self, code: str, retryable: bool = False) -> None:
        super().__init__(code)
        self.code = code
        self.retryable = retryable


class KnowledgePort(Protocol):
    async def request(self, call: KnowledgeCall) -> dict[str, Any]: ...
