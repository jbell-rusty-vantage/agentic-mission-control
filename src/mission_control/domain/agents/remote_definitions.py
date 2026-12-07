"""Canonical remote tool definitions held by catalog items and configuration locks."""

from collections.abc import Mapping, Sequence
from ipaddress import ip_address
from typing import Literal

from mission_control.domain.catalog.catalog_items import ToolDefinition, read_tools
from mission_control.domain.engine.canonical_json import Hash, hash_bytes, write_canonical
from mission_control.domain.json_value import JsonValue

type ProbeReason = Literal["unreachable", "not_mcp", "secret", "private_host", "too_many"]


class ProbeFailed(Exception):
    def __init__(self, reason: ProbeReason) -> None:
        self.reason = reason
        super().__init__(reason)


def public_address(address: str) -> bool:
    ip = ip_address(address)
    return ip.is_global and not ip.is_multicast


def _tools(definitions: Sequence[ToolDefinition]) -> list[JsonValue]:
    return [
        {
            "description": tool.description,
            "input_schema": dict(tool.input_schema),
            "name": tool.name,
        }
        for tool in sorted(definitions, key=lambda tool: tool.name)
    ]


def canonical_definitions(definitions: Sequence[ToolDefinition]) -> bytes:
    return write_canonical(_tools(definitions))


def definitions_hash(definitions: Sequence[ToolDefinition]) -> Hash:
    return hash_bytes(canonical_definitions(definitions))


def lock_definitions(definitions: Sequence[ToolDefinition]) -> Mapping[str, JsonValue]:
    tools = _tools(definitions)
    return {"hash": hash_bytes(write_canonical(tools)), "tools": tools}


def read_lock_definitions(value: Mapping[str, JsonValue]) -> tuple[ToolDefinition, ...]:
    tools = value.get("tools")
    if set(value) != {"hash", "tools"} or not isinstance(tools, list):
        raise ValueError("invalid definitions lock")
    definitions = read_tools(tools)
    if value != lock_definitions(definitions):
        raise ValueError("invalid definitions order or hash")
    return definitions
