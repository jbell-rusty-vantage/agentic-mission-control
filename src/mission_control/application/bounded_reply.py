"""Cut a reply to a limit by removing its least useful parts first (SD-52).

The workflow check and fit callers each supply their own measure, limit and ordered steps.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class TrimStep[Draft]:
    """One way to make a reply shorter, with its condition and the removal it performs."""

    name: str
    can_act: Callable[[Draft], bool]
    act: Callable[[Draft], None]


def trim_until_fits[Draft](
    draft: Draft, measure: Callable[[Draft], int], limit: int, steps: Sequence[TrimStep[Draft]]
) -> bool:
    """Remove one thing at a time with the first step that can act.

    Args:
        draft: The mutable reply draft to shorten.
        measure: The size of the draft in the caller's units.
        limit: The largest size the caller accepts.
        steps: Removals in the order they should be considered.

    Returns:
        True when the draft fits, or False when no step can shorten an oversized draft.
    """
    while measure(draft) > limit:
        step = next((step for step in steps if step.can_act(draft)), None)
        if step is None:
            return False
        step.act(draft)
    return True
