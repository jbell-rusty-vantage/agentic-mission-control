"""Start or recover a sealed run's workflow after its launch transaction."""

from collections.abc import Awaitable, Callable
from typing import Literal, Protocol
from uuid import UUID

from mission_control.domain.engine.unit_wire import RunInput

# Notify the engine of committed work in an application, run and scope.
type Wake = Callable[[str, UUID, str], Awaitable[None]]


class RunStarterPort(Protocol):
    """Start a sealed run or recover its existing workflow."""

    async def start(self, run: RunInput) -> Literal["started", "already_started"]:
        """Start the supplied run or report that its workflow already exists."""
        ...
