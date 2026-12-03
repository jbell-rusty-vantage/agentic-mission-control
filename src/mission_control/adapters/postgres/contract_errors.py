"""Decode named PostgreSQL contract refusals at the adapter boundary."""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import asyncpg

from mission_control.domain.record.entry_types import RecordError


def contract_refusal(error: asyncpg.PostgresError) -> tuple[str, dict[str, Any]] | None:
    if (getattr(error, "sqlstate", "") or "").startswith("MC"):
        return str(getattr(error, "message", error)), json.loads(
            getattr(error, "detail", None) or "{}"
        )
    return None


@contextmanager
def record_refusals() -> Iterator[None]:
    try:
        yield
    except asyncpg.PostgresError as error:
        if refusal := contract_refusal(error):
            raise RecordError(*refusal) from error
        raise
