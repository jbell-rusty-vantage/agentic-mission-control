"""The two faults an adapter raises and the Operation dispatcher maps (01, 7.2 and A5, step 0).

They are declared in the application layer so that an adapter raises them and the dispatcher catches
them without importing an adapter. Neither carries a refusal: the dispatcher makes the refusal, with
nothing of the fault's own text (R-01-62).
"""

from __future__ import annotations


class StoreUnavailable(Exception):
    """A store could not be reached, or the outcome of a commit is not known.

    `reason` is `database` or `object_storage`: the dispatcher refuses `STORE_UNAVAILABLE` with
    it."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class ServiceUnavailable(Exception):
    """Another service could not be reached.

    `reason` names the service, such as `temporal`: the dispatcher refuses `SERVICE_UNAVAILABLE`
    with it."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason
