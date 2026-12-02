"""Inputs crossing the run workflow boundary."""

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class RunInput:
    run_id: UUID
    tenant: UUID
    application: str
    prefix: str
