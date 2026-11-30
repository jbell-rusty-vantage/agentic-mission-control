"""The rule of a remedy's edit (03, 5.9 and A1 step 5.4): an edit `replace` is offered when exactly
one allowed value is within Levenshtein distance 2 of the value written, and at least 1 from it."""

from __future__ import annotations

from collections.abc import Iterable

MAX_EDIT_DISTANCE = 2  # a starting value


def levenshtein(a: str, b: str) -> int:
    previous = list(range(len(b) + 1))
    for i, char_a in enumerate(a, start=1):
        current = [i]
        for j, char_b in enumerate(b, start=1):
            current.append(
                min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (char_a != char_b))
            )
        previous = current
    return previous[-1]


def nearest_one(written: str, allowed: Iterable[str]) -> str | None:
    """The one allowed value within distance 1 to 2 of `written`, or None when none or several
    are."""
    near = sorted(
        {value for value in allowed if 1 <= levenshtein(written, value) <= MAX_EDIT_DISTANCE}
    )
    return near[0] if len(near) == 1 else None
