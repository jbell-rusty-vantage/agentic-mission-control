"""Remote MCP operations as seen by the catalog and bounded agent sessions."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from mission_control.domain.catalog.catalog_items import ToolDefinition
from mission_control.domain.json_value import JsonValue
from mission_control.domain.surface.edge_types import TenantId


class RemoteServerProbe(Protocol):
    async def served(
        self, tenant: TenantId, url: str, headers: Mapping[str, str]
    ) -> tuple[ToolDefinition, ...]: ...


@dataclass(frozen=True)
class RemoteToolResult:
    text: str
    is_error: bool


class RemoteToolCaller(Protocol):
    async def call(
        self,
        tenant: TenantId,
        url: str,
        headers: Mapping[str, str],
        tool: str,
        arguments: Mapping[str, JsonValue],
    ) -> RemoteToolResult: ...
