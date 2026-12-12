"""`dispatch_local` (01, A5): a line of `LOCAL_OPERATIONS`, run by `missionctl` with no server.

No registry, no verifier, no call context, no guard (R-01-49). The request id, the parsing, the
mapping of a fault and of the local handler's result are `dispatch`'s own (`accept_request_id`,
`parse`, `fault_refusal`, `check_handler_result`): a refusal with a code of the edge or a code the
snapshot lacks is a defect, logged, and any exception is `INTERNAL_ERROR`.
"""

from __future__ import annotations

from collections.abc import Collection

from mission_control.application.edge.edge_codes import fault_refusal
from mission_control.application.edge.operation_dispatcher import check_handler_result
from mission_control.application.edge.request_parse import (
    ParseError,
    accept_request_id,
    parse,
    parse_refusal,
)
from mission_control.domain.surface.edge_types import DispatchResult, JsonValue, LocalOperation


def dispatch_local(
    op: LocalOperation,
    fields: JsonValue,
    document: bytes | None,
    request_id: str | None = None,
    *,
    codes: Collection[str],
) -> DispatchResult:
    """A5, `dispatch_local`. `request_id` is `missionctl`'s `--request-id`, when given; `codes`
    are the codes of the snapshot `missionctl` reads."""
    rid, refused = accept_request_id(request_id, op.name)
    if refused is not None:
        return DispatchResult(request_id=rid, reply=None, refusals=(refused,))
    try:
        request = parse(op.request, fields, document, op.document_field)
    except ParseError as error:
        return DispatchResult(request_id=rid, reply=None, refusals=(parse_refusal(op.name, error),))
    try:
        out = op.local(request)
    except Exception as error:
        return DispatchResult(
            request_id=rid, reply=None, refusals=(fault_refusal(rid, op.name, error),)
        )
    return check_handler_result(rid, op.name, out, codes)
