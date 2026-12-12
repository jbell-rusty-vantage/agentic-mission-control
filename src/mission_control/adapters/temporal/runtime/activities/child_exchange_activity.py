"""Wire the durable child allocator to the work queue and the pinned provider implementation."""

import contextlib
import json
from typing import Any

from temporalio import activity
from temporalio.common import WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError

from mission_control.adapters.temporal.runtime.capacity_reporter import RunningActivities
from mission_control.adapters.temporal.runtime.workflows.child_exchange_workflow import (
    ChildExchangeWorkflow,
)
from mission_control.application.engine.child_broker import ChildBroker, exchange_message
from mission_control.application.engine.session_activities import SessionDriveContext
from mission_control.application.engine.session_collaborators import (
    EntrySubmitDesk,
    GateMailbox,
    UnmeteredBudget,
)
from mission_control.application.engine.session_window import SessionWindowKeeper
from mission_control.domain.agents.agent_configuration import (
    ChildProfile,
    EffectiveAgentConfig,
    child_configuration,
    parse_worker_configuration,
)
from mission_control.domain.context.window_rules import WindowSettings
from mission_control.domain.engine.canonical_json import hash_bytes, hash_canonical
from mission_control.domain.engine.session_wire import ChildExchange
from mission_control.domain.engine.temporal_names import name_task_queue
from mission_control.domain.surface.edge_types import TenantId


class ChildActivity:
    def __init__(
        self,
        installation: str,
        rows: Any,
        temporal: Any,
        custody: Any,
        recorder: Any,
        drive_exchange: Any,
        units: Any,
        running: RunningActivities,
    ) -> None:
        self.queue = name_task_queue(installation, "agent-child")
        self.rows = rows
        self.temporal, self.custody, self.recorder, self.drive_exchange, self.units = (
            temporal,
            custody,
            recorder,
            drive_exchange,
            units,
        )
        self.service = ChildBroker(self.rows, custody, self.dispatch, running.tool_slot)

    async def dispatch(self, exchange: ChildExchange) -> None:
        client = await self.temporal.wait_connected()
        with contextlib.suppress(WorkflowAlreadyStartedError):
            await client.start_workflow(
                ChildExchangeWorkflow.run,
                exchange,
                id="mc-child-" + hash_canonical(exchange).split(":")[1],
                task_queue=self.queue,
                id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
            )

    @activity.defn(name="mc.drive_child_exchange.v1")
    async def execute(self, exchange: ChildExchange) -> None:
        row = await self.rows.load(exchange)
        if (
            not row
            or row["reply_kind"]
            or row["state"] not in ("requested", "running")
            or row["exchange"] != exchange.number
        ):
            return
        unit, session, name, number = (
            exchange.unit,
            exchange.session,
            exchange.name,
            exchange.number,
        )
        cfg, profile = await self._configuration(exchange, row)
        ref = {"name": name, "exchange": number}
        bound = await self.service.invoke(unit, session, cfg, name, f"begin:{number}", "begin", ref)
        if "error" in bound:
            return
        try:
            result = await self._generations(exchange, row, cfg, profile)
        except Exception as error:
            if activity.info().attempt < 3:
                raise
            result = "fault", type(error).__name__
        if result is not None:
            verb, reply = result
            await self.service.invoke(
                unit, session, cfg, name, f"deliver:{number}", verb, {**ref, "text": reply}
            )

    async def _configuration(
        self, exchange: ChildExchange, row: dict[str, Any]
    ) -> tuple[EffectiveAgentConfig, ChildProfile]:
        raw = await self._pinned_bytes(TenantId(exchange.unit.tenant), row["configuration_hash"])
        cfg = parse_worker_configuration(raw)
        if not isinstance(cfg, EffectiveAgentConfig):
            raise ValueError("missing parent roster")
        profile = next(
            p for p in cfg.roster if p.name == row["profile"] and p.hash == row["profile_hash"]
        )
        return cfg, profile

    async def _pinned_bytes(self, tenant: TenantId, digest: str) -> bytes:
        raw: bytes = await self.custody.get(tenant, digest)
        if hash_bytes(raw) != digest:
            raise ValueError("child artifact hash mismatch")
        return raw

    async def _message(
        self, tenant: TenantId, request: bytes, number: int, row: dict[str, Any]
    ) -> str:
        message = exchange_message(request)
        if row.get("summary_hash") and number == row.get("source_exchange"):
            summary = json.loads(await self._pinned_bytes(tenant, row["summary_hash"]))
            message += "\nPrevious child session summary:\n" + summary["summary"]
        return message

    def _context(
        self,
        exchange: ChildExchange,
        cfg: EffectiveAgentConfig,
        child: EffectiveAgentConfig,
        generation: int,
        driver: tuple[int, int],
    ) -> SessionDriveContext:
        unit, session, name = exchange.unit, exchange.session, exchange.name
        return SessionDriveContext(
            (),
            0,
            None,
            None,
            120,
            driver,
            self.recorder.sink(unit, session, sub="sub:" + name, provider=cfg.provider),
            GateMailbox.for_child(self.units, unit, session, name, generation, driver),
            UnmeteredBudget(),
            SessionWindowKeeper(
                cfg.window or WindowSettings(),
                child=True,
                address=unit.address + "/sub:" + name,
                session=session,
                inputs=[],
                feedback=None,
            ),
            EntrySubmitDesk(child, set()),
            lambda _: None,
        )

    async def _generations(
        self,
        exchange: ChildExchange,
        row: dict[str, Any],
        cfg: EffectiveAgentConfig,
        profile: ChildProfile,
    ) -> tuple[str, str] | None:
        unit, session = exchange.unit, exchange.session
        name, number = exchange.name, exchange.number
        tenant = TenantId(unit.tenant)
        child = child_configuration(cfg, profile)
        driver = (number, activity.info().attempt)
        context = self._context(exchange, cfg, child, row["generation"], driver)
        request = await self._pinned_bytes(tenant, row["request_hash"])
        while True:
            generation = row["generation"]
            message = await self._message(tenant, request, number, row)
            verb, reply = await self.drive_exchange(
                unit,
                session,
                profile,
                child,
                context,
                name,
                number,
                row["thread_id"],
                message,
                generation,
            )
            if verb != "relay":
                return verb, reply
            rotated = await self.rows.rotate(exchange, generation, reply)
            if rotated["state"] != "rotated":
                return None
            row = {**rotated, "source_exchange": number}
            context.mailbox = GateMailbox.for_child(
                self.units, unit, session, name, row["generation"], driver
            )
