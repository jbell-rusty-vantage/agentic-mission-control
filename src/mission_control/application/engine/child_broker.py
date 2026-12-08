"""Bind child operations to the caller's sealed session and immutable request bodies."""

import asyncio
import json
from collections.abc import Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from time import monotonic
from typing import Any, Protocol

from mission_control.application.ports.blob_custody_port import BlobBytes
from mission_control.application.ports.provider_port import DriveContext
from mission_control.domain.agents.agent_configuration import (
    EffectiveAgentConfig,
    WorkerConfiguration,
)
from mission_control.domain.engine.canonical_json import hash_canonical, write_canonical
from mission_control.domain.engine.unit_wire import UnitRef
from mission_control.domain.surface.edge_types import TenantId


@dataclass(frozen=True)
class ChildExchange:
    unit: UnitRef
    session: int
    name: str
    number: int


class ChildRows(Protocol):
    async def apply(
        self,
        unit: UnitRef,
        session: int,
        actor: str,
        call: str,
        digest: str,
        verb: str,
        name: str,
        fields: dict[str, Any],
    ) -> Any: ...

    async def load(self, exchange: ChildExchange) -> dict[str, Any] | None: ...


class ChildBroker:
    def __init__(
        self,
        rows: ChildRows,
        blobs: BlobBytes,
        dispatch: Callable[[ChildExchange], Awaitable[None]],
        tool_slot: Callable[[bool], AbstractAsyncContextManager[None]],
    ) -> None:
        self.rows, self.blobs, self.dispatch = rows, blobs, dispatch
        self.tool_slot = tool_slot

    async def invoke(
        self,
        unit: UnitRef,
        session: int,
        cfg: EffectiveAgentConfig,
        actor: str,
        call: str,
        verb: str,
        args: Mapping[str, Any],
    ) -> Any:
        name = str(args.get("name", args.get("profile", "")))
        digest = hash_canonical({"verb": verb, "args": args})
        tenant = TenantId(unit.tenant)
        fields = {k: v for k, v in args.items() if k in {"profile", "names", "exchange"}}
        if verb in ("spawn", "native_spawn"):
            profile = next((p for p in cfg.roster if p.name == args.get("profile")), None)
            if profile is None:
                return {"error": "SUBAGENT_UNKNOWN"}
            fields["profile_hash"] = profile.hash
        if verb in ("spawn", "native_spawn", "send", "resume"):
            fields["request_hash"] = await self.blobs.put(
                tenant, write_canonical(args), "application/json"
            )
        if verb in ("report", "ask_back", "fault"):
            raw = str(args["text"]).encode()
            fields["reply_hash"] = await self.blobs.put(tenant, raw, "text/plain")
        deadline = monotonic() + min(60, max(1, int(args.get("seconds", 1))))
        while True:
            if verb == "wait":
                fields["timeout"] = monotonic() >= deadline
            result = await self.rows.apply(unit, session, actor, call, digest, verb, name, fields)
            if verb != "wait" or not result.get("timed_out") or fields["timeout"]:
                break
            await asyncio.sleep(min(0.2, max(0, deadline - monotonic())))
        if isinstance(result, dict) and "error" not in result:
            if verb in ("spawn", "send", "resume") and result["state"] == "requested":
                await self.dispatch(
                    ChildExchange(unit, session, result["name"], result["exchange"])
                )
            if verb == "wait":
                for row in result["replies"]:
                    ref = row["reply_hash"]
                    row["text"] = (await self.blobs.get(tenant, ref)).decode()[:8000] if ref else ""
        return result


def exchange_message(raw: bytes) -> str:
    body = json.loads(raw)
    if "objective" in body:
        return "\n".join(
            str(body[k])
            for k in ("objective", "answer_form", "guidance", "boundaries")
            if body.get(k)
        )
    return str(body["message"])


@dataclass(frozen=True)
class BoundChildren:
    service: ChildBroker
    unit: UnitRef
    session: int
    cfg: EffectiveAgentConfig
    scope: Callable[[str, WorkerConfiguration], DriveContext]

    def tool_slot(self, waiting: bool) -> AbstractAsyncContextManager[None]:
        return self.service.tool_slot(waiting)

    async def invoke(self, actor: str, call: str, verb: str, args: Mapping[str, Any]) -> Any:
        return await self.service.invoke(self.unit, self.session, self.cfg, actor, call, verb, args)
