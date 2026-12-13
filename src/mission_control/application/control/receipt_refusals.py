"""Answer a receipt's failed state as the refusal it stands for (U23, decision 12).

The control, run and access services pass on the JSON receipt a contract function returns. Its
`state` is either an outcome the caller acts on (`accepted`, `applied`, `pending`, a page of the
feed), which stays the reply, or a failure: nothing happened. `refusal_for` turns a failure into
its registered code (`domain/engine/control_codes.py`), the old state word kept as the reason
where it adds something, and a `why` that says what was found. Every service that passes on a
receipt calls it before returning; a failure the service itself finds is a `RefusalFactory.make`.

Used by: CommandDesk, EntryReads, ReviewDesk, OutputEdits, ForkPlans, ForkGroups, TakeoverDesk,
PersonActs, RecordGrants, RunReader, RunControl.
"""

from collections.abc import Mapping
from types import MappingProxyType

from mission_control.application.refusals import RefusalFactory
from mission_control.domain.json_value import JsonValue
from mission_control.domain.surface.edge_types import Refusal

# The contract's word for a command it stored as stale (`addressed_command.disposition` `stale`).
STALE_COMMAND = "MCF02"
# The contract's word for a takeover step its transfer's state does not allow (also the notebook's
# answer when it cannot hold, export or regrant the workspace).
TAKEOVER_REFUSED = "MCF06"

# The reason a limit was not extended: the run moved on from the position shown, or the container
# holds no limit (the contract answers nothing for both). The reply type still names it, so that
# the contract hash stays (`LimitReply.state`); the service refuses instead of replying it.
LIMIT_NOT_EXTENDED = "stale_or_ineligible"

# What each failed state found, as the refusal's `why`. Keyed by the state word a receipt holds
# (the contract functions' and the services' words, unchanged in SQL).
WHY_OF_STATE: Mapping[str, str] = MappingProxyType(
    {
        "unavailable": "Nothing of that id is yours to act on here: it is absent, ended, or out "
        "of your grant.",
        "scope_unavailable": "The act needs the whole run's scope, and the checkpoint is inside "
        "a container.",
        "action_unavailable": "The checkpoint does not offer that action.",
        "ineligible": "No checkpoint round of that id is waiting for your decision.",
        "not_approved": "The reviewer's answer approved no edit of that revision with those bytes.",
        "MCF02": "The target moved on since it was read: another generation, version or stop.",
        "stale": "The target moved on since it was read: another generation, version or stop.",
        "stale_generation": "Another line was chosen since the fork group was read.",
        "stale_display": "The packet shown is no longer the round's packet.",
        "stale_frontier": "The frontier shown is no longer the checkpoint's frontier.",
        "stale_head": "The revision shown is no longer the output's head.",
        "stale_plan": "The fork plan lapsed or its bytes are not the plan named.",
        "stale_review": "The review that approved the edit is no longer live.",
        "already_decided": "The request was already answered with another choice.",
        LIMIT_NOT_EXTENDED: "The run moved on from the position shown, or the container holds "
        "no limit to extend.",
        "MCF01": "The request id already names a different act.",
        "conflict": "The id already names a different act.",
        "operation_conflict": "An edit was already confirmed under this request with other bytes.",
        "invalid": "The contract function refused the act's values.",
        "unsupported_target": "A relay or an interrupt cannot reach a unit a native child drives.",
        "wrong_subject": "The decision names revisions or a producer the packet does not hold.",
        "rewind_required": "Later work already read the revision this act would replace; go "
        "back to that stage first.",
        "refused": "The answer names a version or a choice the request does not offer now.",
        "wrong_diff": "A line's diff hash is not the prepared plan's.",
        "point_unavailable": "The fork point is no longer in the run's record.",
        "source_published": "The source run already published its exports.",
        "effect_already_started": "An effect after the fork point already started.",
        "MCF06": "The workspace's transfer is not in a state this step can take.",
        "rejudge_required": "The checkpoint asks for a new judgement before an edit.",
        "funding_required": "You are not the payer of the run this act would fund.",
        "pending_authority_required": "A destination run lacks your approval of its configuration.",
        "allocation_in_use": "Your open runs already hold more than the new ceiling, or use "
        "the price being changed.",
        "budget_wait": "The fork needs {required_usd} USD; your policy has {available_usd} USD "
        "left.",
    }
)

# Each failed state: its code, and the reason it keeps (None where the word adds nothing).
RECEIPT_REFUSALS: Mapping[str, tuple[str, str | None]] = MappingProxyType(
    {
        "unavailable": ("TARGET_UNAVAILABLE", None),
        "scope_unavailable": ("TARGET_UNAVAILABLE", "scope_unavailable"),
        "action_unavailable": ("TARGET_UNAVAILABLE", "action_unavailable"),
        "ineligible": ("TARGET_UNAVAILABLE", "ineligible"),
        "not_approved": ("TARGET_UNAVAILABLE", "not_approved"),
        "MCF02": ("TARGET_CHANGED", "stale"),
        "stale": ("TARGET_CHANGED", "stale"),
        "stale_generation": ("TARGET_CHANGED", "stale_generation"),
        "stale_display": ("TARGET_CHANGED", "stale_display"),
        "stale_frontier": ("TARGET_CHANGED", "stale_frontier"),
        "stale_head": ("TARGET_CHANGED", "stale_head"),
        "stale_plan": ("TARGET_CHANGED", "stale_plan"),
        "stale_review": ("TARGET_CHANGED", "stale_review"),
        "already_decided": ("TARGET_CHANGED", "already_decided"),
        "MCF01": ("CONTENT_CONFLICT", None),
        "conflict": ("CONTENT_CONFLICT", None),
        "operation_conflict": ("CONTENT_CONFLICT", None),
        "invalid": ("ACT_INVALID", None),
        "unsupported_target": ("ACT_INVALID", "unsupported_target"),
        "wrong_subject": ("ACT_INVALID", "wrong_subject"),
        "rewind_required": ("ACT_INVALID", "rewind_required"),
        "refused": ("ACT_INVALID", "not_offered"),
        "wrong_diff": ("ACT_INVALID", "wrong_diff"),
        "point_unavailable": ("FORK_POINT_UNAVAILABLE", None),
        "source_published": ("FORK_POINT_UNAVAILABLE", "source_published"),
        "effect_already_started": ("FORK_POINT_UNAVAILABLE", "effect_already_started"),
        "MCF06": ("TAKEOVER_UNAVAILABLE", None),
        "rejudge_required": ("REJUDGE_REQUIRED", "contract"),
        "funding_required": ("FUNDING_REQUIRED", "not_payer"),
        "pending_authority_required": ("FUNDING_REQUIRED", "pending_authority_required"),
        "allocation_in_use": ("FUNDING_REQUIRED", "allocation_in_use"),
        "budget_wait": ("FUNDING_REQUIRED", "budget_wait"),
    }
)


def refusal_for(
    receipt: Mapping[str, JsonValue] | None, refusals: RefusalFactory
) -> Refusal | None:
    """The refusal a receipt's state stands for, or None when the receipt is an outcome.

    Args:
        receipt: The receipt a contract function returned; None (no row) is `unavailable`.
        refusals: Makes the registered refusal.

    Returns:
        The refusal for a failed state, with the old word as its reason where it keeps one and
        the receipt's `field` as ACT_INVALID's reason; None for an outcome.
    """
    state = "unavailable" if receipt is None else str(receipt.get("state", ""))
    found = RECEIPT_REFUSALS.get(state)
    if found is None:
        return None
    code, reason = found
    field = None if receipt is None else receipt.get("field")
    if code == "ACT_INVALID" and isinstance(field, str):
        reason = field
    words = {key: str(value) for key, value in (receipt or {}).items()}
    return refusals.make(code, reason=reason, why=WHY_OF_STATE[state].format_map(words))
