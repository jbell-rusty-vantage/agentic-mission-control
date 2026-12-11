"""The repeat after a passing fault (01, A6; R-01-61; SD-11).

The two surfaces an agent reads never hand it a passing fault: the MCP binder calls
`dispatch_with_retry`, which is `repeat_passing` over `dispatch`, and `missionctl` calls
`repeat_passing` over its request to the API. Every try carries the same request id (7.6,
invariant 4). Three tries and the two waits are starting values.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace

from mission_control.application.edge.edge_codes import HANDED_OVER_REMEDY
from mission_control.domain.surface.edge_types import DispatchResult, Refusal, Remedy

TRIES = 3
WAITS_SECONDS = (0.5, 2.0)  # before the second try, and before the third


def _is_passing(result: DispatchResult) -> bool:
    first = result.refusals[0] if result.refusals else None
    return first is not None and first.kind == "passing" and first.retry_safe


def _hand_over(first: Refusal) -> Refusal:
    """A6, step 3: a fault still passing after the last try, handed over to a person, its code and
    reason unchanged."""
    reason = first.reason if first.reason is not None else first.code
    return replace(
        first,
        kind="needs_person",
        retry_safe=False,
        remedy=Remedy(text=HANDED_OVER_REMEDY.format(reason=reason, tries=TRIES)),
    )


async def repeat_passing(
    once: Callable[[str], Awaitable[DispatchResult]],
    request_id: str,
    *,
    wait: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> DispatchResult:
    """A6: send again while the first refusal is passing and safe to repeat, at most three tries
    in all; a first refusal still passing after the third is returned as `needs_person`."""
    result = await once(request_id)
    tries = 1
    while _is_passing(result) and tries < TRIES:
        await wait(WAITS_SECONDS[tries - 1])
        result = await once(request_id)
        tries += 1
    if _is_passing(result):
        first, *rest = result.refusals
        result = replace(result, refusals=(_hand_over(first), *rest))
    return result
