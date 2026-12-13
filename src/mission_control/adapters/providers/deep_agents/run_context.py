"""Per-drive collaborators available only inside the graph's async context."""

from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from langgraph.runtime import RunControl

from mission_control.adapters.local.workspace_notebook import WorkspaceNotebook
from mission_control.application.ports.blob_custody_port import BlobBytes
from mission_control.application.ports.provider_port import DriveContext, SessionSpec
from mission_control.domain.agents.agent_configuration import WorkerConfiguration
from mission_control.domain.engine.session_wire import SessionEnd


@dataclass
class RunContext:
    ctx: DriveContext
    spec: SessionSpec
    custody: BlobBytes
    control: RunControl
    cfg: WorkerConfiguration
    first_input: bool = False
    delivery_checked: bool = False
    workspace_generation: str | None = None
    notebook_epoch: int | None = None
    notebook: WorkspaceNotebook | None = None
    end: SessionEnd = "complete"
    disposition_turn: str | None = None
    window: dict[str, Any] | None = None
    required_opens: tuple[dict[str, Any], ...] = ()


CURRENT_RUN: ContextVar[RunContext] = ContextVar("mission_control_drive")
