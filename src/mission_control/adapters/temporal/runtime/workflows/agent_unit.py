"""Drive one admitted agent attempt on its pinned workflow version."""

from __future__ import annotations

import asyncio
import contextlib
from datetime import timedelta
from typing import TypedDict

from temporalio import workflow
from temporalio.common import RetryPolicy, VersioningBehavior
from temporalio.exceptions import ActivityError, ApplicationError, CancelledError, FailureError
from temporalio.workflow import ActivityCancellationType, ActivityHandle

with workflow.unsafe.imports_passed_through():
    from mission_control.domain.engine.session_wire import (
        DriveOutcome,
        SessionClose,
        SessionState,
        UnitCarry,
        opening_state,
        settlement,
        settlement_of,
    )
    from mission_control.domain.engine.unit_wire import (
        ClaimHintInput,
        Hint,
        HintClaim,
        Settled,
        SettleInput,
        SettlementClass,
        UnitStart,
    )

RETRY = RetryPolicy(
    maximum_interval=timedelta(seconds=30),
    non_retryable_error_types=["ProviderRefused", "TurnUncertain", "ProviderDefect"],
)


class ShortOptions(TypedDict):
    start_to_close_timeout: timedelta
    retry_policy: RetryPolicy


SHORT: ShortOptions = {"start_to_close_timeout": timedelta(seconds=60), "retry_policy": RETRY}

SEGMENT = timedelta(hours=6)
REPAIR = timedelta(hours=1)


def settle_of(e: ActivityError) -> SettlementClass:
    return settlement_of(e.cause.type or "") if isinstance(e.cause, ApplicationError) else "fault"


@workflow.defn(name="mc.unit.agent.v2", versioning_behavior=VersioningBehavior.PINNED)
class AgentUnitWorkflow:
    def __init__(self) -> None:
        self.wakes = 0
        self.seen = 0
        self.drives = 0
        self.drive_handle: ActivityHandle[DriveOutcome] | None = None

    @workflow.signal
    def hint(self, h: Hint) -> None:
        self.wakes += 1
        if h.kind == "interrupt" and self.drive_handle is not None and not self.drive_handle.done():
            self.drive_handle.cancel()

    @workflow.run
    async def run(self, u: UnitStart, carried: UnitCarry | None) -> None:
        s = carried.state if carried else opening_state(u)
        settle: SettlementClass = "fault"
        carry: UnitCarry | None = None
        self.drives = carried.drives if carried else 0
        try:
            if carried is None:
                # 10, section 10: a sandbox's recipe may take minutes; the activity beats.
                s = await workflow.execute_activity(
                    "prepare_session",
                    u,
                    result_type=SessionState,
                    start_to_close_timeout=timedelta(minutes=15),
                    heartbeat_timeout=timedelta(seconds=30),
                    retry_policy=RETRY,
                )
                if not s.stop:
                    s = await workflow.execute_activity(
                        "deliver_plan", s, result_type=SessionState, **SHORT
                    )
            s, settle, carry = await self.drive_loop(u, s, carried.repairs if carried else 0)
            if carry is None and not s.stop:
                s = await workflow.execute_activity(
                    "collect_and_snapshot", s, result_type=SessionState, **SHORT
                )
        except ActivityError as e:
            settle = "stopped" if workflow.cancellation_reason() is not None else settle_of(e)
        except asyncio.CancelledError:
            settle = "stopped"
        finally:
            if carry is None:
                await self.closing(u, s, settle)
        if carry is not None:
            workflow.continue_as_new(args=[u, carry])

    async def drive_loop(
        self, u: UnitStart, s: SessionState, repairs: int
    ) -> tuple[SessionState, SettlementClass, UnitCarry | None]:
        while not s.stop:
            if workflow.info().is_continue_as_new_suggested():
                return s, "fault", UnitCarry(s, repairs, self.drives)
            r = await self.drive(s, repairs)
            s = r.state
            if r.kind in ("waiting", "paused"):
                notify = r.kind == "paused" and workflow.patched("command-condition-hint-v1")
                if notify:
                    await self.notify_condition(u)
                s = await self.wait_release(s)
                if notify and not s.stop:
                    await self.notify_condition(u)
                continue
            if r.kind == "relay":
                s = await workflow.execute_activity(
                    "relay_session", s, result_type=SessionState, **SHORT
                )
                continue
            if r.kind in ("segment", "interrupted"):
                continue
            s = await workflow.execute_activity(
                "check_outputs", s, result_type=SessionState, **SHORT
            )
            if s.stop:
                break
            if s.owed and r.end == "complete" and repairs < u.repair_turns:
                repairs += 1
                continue
            if r.end is None:
                raise ValueError("ended drive requires a session ending")
            return s, settlement(s.owed, r.end), None
        return s, "stopped", None

    async def notify_condition(self, start: UnitStart) -> None:
        with contextlib.suppress(FailureError):
            await workflow.get_external_workflow_handle(start.scope_workflow_id).signal(
                "hint", Hint("wake", start.unit.address, start.unit.attempt)
            )

    async def drive(self, s: SessionState, repairs: int) -> DriveOutcome:
        self.seen = self.wakes
        self.drives += 1
        self.drive_handle = workflow.start_activity(
            "drive_session",
            args=[s, repairs, self.drives],
            result_type=DriveOutcome,
            start_to_close_timeout=REPAIR if repairs else SEGMENT,
            heartbeat_timeout=timedelta(seconds=30),
            cancellation_type=ActivityCancellationType.WAIT_CANCELLATION_COMPLETED,
            retry_policy=RETRY,
        )
        try:
            return await self.drive_handle
        except ActivityError as e:
            if isinstance(e.cause, CancelledError) and workflow.cancellation_reason() is None:
                return DriveOutcome("interrupted", None, s)
            raise
        except asyncio.CancelledError:
            if workflow.cancellation_reason() is None:
                return DriveOutcome("interrupted", None, s)
            raise
        finally:
            self.drive_handle = None

    async def wait_release(self, s: SessionState) -> SessionState:
        seen = self.seen
        while not s.stop and s.release_id is None:

            def received_hint(seen: int = seen) -> bool:
                return self.wakes > seen

            if (
                s.wait_id
                and s.wait_id.startswith("paused:")
                and workflow.patched("command-resume-reconcile-v1")
            ):
                # A committed resume remains observable if its hint never arrived.
                with contextlib.suppress(TimeoutError):
                    await workflow.wait_condition(received_hint, timeout=timedelta(seconds=3))
            else:
                await workflow.wait_condition(received_hint)
            seen = self.wakes
            s = await workflow.execute_activity(
                "read_release", s, result_type=SessionState, **SHORT
            )
        return s

    async def closing(self, u: UnitStart, s: SessionState, settle: SettlementClass) -> None:
        closing = self.close(u, s, settle)
        try:
            task = asyncio.create_task(closing)
        except BaseException:
            # Temporal can evict a cached workflow before its loop accepts a new task.
            closing.close()
            raise
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                if task.cancelled():
                    raise
        task.result()

    async def close(self, u: UnitStart, s: SessionState, settle: SettlementClass) -> None:
        await workflow.execute_activity("end_session", SessionClose(s, settle), **SHORT)
        await workflow.execute_activity(
            "unit.settle_attempt", SettleInput(s.unit, settle), result_type=Settled, **SHORT
        )
        await workflow.execute_activity("teardown", s, **SHORT)
        claim = await workflow.execute_activity(
            "unit.claim_hint",
            ClaimHintInput(s.unit, u.scope_workflow_id),
            result_type=HintClaim,
            **SHORT,
        )
        if claim.needed:
            with contextlib.suppress(FailureError):
                await workflow.get_external_workflow_handle(u.scope_workflow_id).signal(
                    "hint", Hint("unit_settled", s.unit.address, s.unit.attempt)
                )
