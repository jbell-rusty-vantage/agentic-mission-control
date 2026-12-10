"""Workflow publication reads approved configurations through the PostgreSQL launch view."""

from typing import Protocol

from mission_control.application.launch.launch_rows import LaunchScope, LaunchView
from mission_control.domain.engine.scheduler.state import RunId


class LaunchViewPort(Protocol):
    """Read the launch and approval recorded for a tenant's run."""

    async def launch_view(self, scope: LaunchScope, run_id: RunId) -> LaunchView | None: ...
