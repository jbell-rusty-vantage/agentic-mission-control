"""Start or recover a sealed run's workflow after its launch transaction."""

from typing import Literal, Protocol

from mission_control.domain.engine.unit_wire import RunInput


class RunStarterPort(Protocol):
    async def start(self, run: RunInput) -> Literal["started", "already_started"]: ...
