"""DraftCompiler asks a window composer to forecast the resolved stages."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol

from mission_control.domain.engine.compiler.compile_types import (
    Address,
    ResolvedStage,
)
from mission_control.domain.surface.edge_types import JsonValue

Document = Mapping[str, JsonValue]


class ForecastUnavailable(Exception):
    """The composer has no forecast for the graph."""


class WindowComposerPort(Protocol):
    """Forecast the windows used by the resolved stages."""

    async def forecast(self, stages: Mapping[Address, ResolvedStage]) -> Document: ...
