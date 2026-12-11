"""Summarize receipt replies for operation specs and documentation previews."""

from collections.abc import Callable, Mapping
from typing import Protocol

from mission_control.domain.json_value import JsonValue
from mission_control.domain.surface.operation_spec import Rendered

# These existing receipt states mean the requested action or read did not succeed.
FAILED_RECEIPT_STATES = frozenset(
    {
        "invalid",
        "unavailable",
        "fresh_assertion_required",
        "ineligible",
        "stale_or_ineligible",
        "point_unavailable",
        "conflict",
        "revoked",
        "MCF06",
        "absent",
        "rejudge_required",
    }
)
# Bound the preview independently of the structured reply.
RECEIPT_FIELDS_SHOWN = 10
RECEIPT_VALUE_LENGTH = 120


class ReceiptReply(Protocol):
    """A reply with a structured receipt."""

    @property
    def receipt(self) -> Mapping[str, JsonValue]:
        """Return the receipt supplied by the operation."""
        ...


def shortened(value: object) -> str:
    """Fit one receipt value in the preview width."""
    text = str(value)
    return text if len(text) <= RECEIPT_VALUE_LENGTH else text[: RECEIPT_VALUE_LENGTH - 1] + "…"


def make_receipt_renderer(
    what: str,
    follow: Callable[[Mapping[str, JsonValue]], tuple[str, ...]] | tuple[str, ...] = (),
) -> Callable[[ReceiptReply], Rendered]:
    """Build a preview that leads with the state and offers next calls on success.

    Args:
        what: Label for the operation's receipt.
        follow: Next calls or a function that derives them from a successful receipt.

    Returns:
        A renderer for the structured receipt reply.
    """

    def render(reply: ReceiptReply) -> Rendered:
        receipt = reply.receipt
        state = str(receipt.get("state", "ok"))
        lines = tuple(
            f"{name}: {shortened(value)}" for name, value in receipt.items() if name != "state"
        )[:RECEIPT_FIELDS_SHOWN]
        if state in FAILED_RECEIPT_STATES:
            return Rendered(headline=f"{what}: {state} (nothing was changed)", lines=lines)
        next_calls = follow(receipt) if callable(follow) else follow
        return Rendered(headline=f"{what}: {state}", lines=lines, next=next_calls)

    return render
