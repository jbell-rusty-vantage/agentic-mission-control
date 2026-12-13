"""Defect: a failed receipt state is answered as a successful reply, or an outcome as a refusal.

U23: each failed state of the control, run and access acts is its registered refusal, with its old
word as the reason and a why that says what was found; an outcome stays the reply.
"""

from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from mission_control.application.control.receipt_refusals import (
    RECEIPT_REFUSALS,
    WHY_OF_STATE,
    refusal_for,
)
from mission_control.application.control.run_control import RunControl
from mission_control.application.engine.run_reads import (
    ExtendLimitRequest,
    ShowRunRequest,
)
from mission_control.application.engine.steering import (
    Command,
    CommandDesk,
    CommandLookup,
    CommandReply,
    CommandTarget,
)
from mission_control.application.refusals import RefusalFactory
from mission_control.domain.engine.compiler.registry.release_registries import release_registries
from mission_control.domain.engine.control_codes import CONTROL_CODES
from mission_control.domain.surface.edge_types import Actor, CallContext, Refusal

REGISTRIES = release_registries()
REFUSALS = RefusalFactory(REGISTRIES)
OUTCOMES = (
    "accepted",
    "applied",
    "granted",
    "revoked",
    "pending",
    "settled",
    "snapshot",
    "changes",
    "narrow_prefix",
    "unknown_cursor",
    "selected",
    "started",
    "effective",
    "answered",
    "prepared",
    "expired",
    "available",
    "other_pause",
    "agent_in_control",
)


def call() -> CallContext:
    person = uuid4()
    return CallContext(uuid4(), "local", person, (Actor(person, "person"),), {}, "r", "api", None)


def test_every_failed_state_names_a_registered_code_and_reason_with_a_why() -> None:
    for state, (code, reason) in RECEIPT_REFUSALS.items():
        entry = REGISTRIES.entry(code)
        assert entry.kind is not None, code
        assert reason is None or reason in entry.reasons, (state, reason)
        assert state in WHY_OF_STATE, state
    for code in CONTROL_CODES:
        assert not any(name in code.meaning + code.what_to_change for name in ("control_", "run_"))


@pytest.mark.parametrize("state", OUTCOMES)
def test_an_outcome_stays_the_reply(state: str) -> None:
    assert refusal_for({"state": state}, REFUSALS) is None


def test_a_failure_keeps_its_word_and_what_was_found() -> None:
    wait = refusal_for(
        {"state": "budget_wait", "available_usd": "1.20", "required_usd": "3.00"}, REFUSALS
    )
    assert wait is not None and (wait.code, wait.reason) == ("FUNDING_REQUIRED", "budget_wait")
    assert wait.why == "The fork needs 3.00 USD; your policy has 1.20 USD left."
    edit = refusal_for({"state": "invalid", "field": "data_base64"}, REFUSALS)
    assert edit is not None and (edit.code, edit.reason) == ("ACT_INVALID", "data_base64")
    absent = refusal_for(None, REFUSALS)
    assert absent is not None and (absent.code, absent.reason) == ("TARGET_UNAVAILABLE", None)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("state", "code"),
    [
        ("MCF01", "CONTENT_CONFLICT"),
        ("MCF02", "TARGET_CHANGED"),
        ("unavailable", "TARGET_UNAVAILABLE"),
        ("unsupported_target", "ACT_INVALID"),
    ],
)
async def test_a_command_the_contract_refuses_is_a_refusal(state: str, code: str) -> None:
    rows = AsyncMock()
    rows.accept_command.return_value = {"state": state}
    desk = CommandDesk(rows, AsyncMock(), AsyncMock(), REFUSALS)
    target = CommandTarget(uuid4(), "frame", 1, 1)
    result = await desk.accept(call(), Command(target, "tell", {"message": "Focus."}))
    assert isinstance(result, Refusal) and result.code == code


@pytest.mark.asyncio
async def test_a_stored_stale_command_reads_as_a_reply() -> None:
    rows = AsyncMock()
    rows.read_command.return_value = {"state": "MCF02", "kind": "tell"}
    desk = CommandDesk(rows, AsyncMock(), AsyncMock(), REFUSALS)
    lookup = CommandLookup(uuid4(), uuid4(), "c-1")
    assert await desk.read_command(call(), lookup) == CommandReply(
        {"state": "stale", "kind": "tell"}
    )
    rows.read_command.return_value = {"state": "unavailable"}
    missing = await desk.read_command(call(), lookup)
    assert isinstance(missing, Refusal) and missing.code == "TARGET_UNAVAILABLE"


@pytest.mark.asyncio
async def test_a_stop_of_an_ended_run_and_a_stale_limit_are_refused() -> None:
    rows = AsyncMock()
    rows.request_stop.return_value = None
    rows.extend_limit.return_value = None
    control = RunControl(rows, REFUSALS, AsyncMock())
    stopped = await control.stop(call(), ShowRunRequest(uuid4()))
    assert isinstance(stopped, Refusal) and stopped.code == "TARGET_UNAVAILABLE"
    extended = await control.extend_limit(call(), ExtendLimitRequest(uuid4(), "fan", 3, 4))
    assert isinstance(extended, Refusal)
    assert (extended.code, extended.reason) == ("TARGET_CHANGED", "stale_or_ineligible")
