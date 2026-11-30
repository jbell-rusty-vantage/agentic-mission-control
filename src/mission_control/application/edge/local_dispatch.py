"""`dispatch_local` (01, A5): a line of `LOCAL_OPERATIONS`, run by `missionctl` with no server.

No registry, no verifier, no call context, no guard (R-01-49). The request is parsed as `dispatch`
parses it, and the local handler's result is mapped as `dispatch` maps a handler's: a refusal with a
code of the edge is a defect, and any exception is `INTERNAL_ERROR`.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping

from mission_control.application.edge.edge_codes import (
    EDGE_CODES,
    REQUEST_ID_WHY,
    edge_refusal,
    request_invalid,
)
from mission_control.application.edge.request_parse import (
    ParseError,
    is_request_id,
    mint_request_id,
    parse,
)
from mission_control.domain.surface.edge_types import (
    DispatchResult,
    JsonValue,
    LocalOperation,
    Refusal,
)

_LOG = logging.getLogger("mission_control.edge")


def dispatch_local(
    op: LocalOperation,
    fields: Mapping[str, JsonValue],
    document: bytes | None,
    request_id: str | None = None,
) -> DispatchResult:
    """A5, `dispatch_local`. `request_id` is `missionctl`'s `--request-id`, when given."""
    rid = request_id if request_id is not None and is_request_id(request_id) else mint_request_id()

    def refused(*refusals: Refusal) -> DispatchResult:
        return DispatchResult(request_id=rid, reply=None, refusals=refusals)

    if request_id is not None and rid != request_id:
        why = REQUEST_ID_WHY
        return refused(edge_refusal("REQUEST_INVALID", op.name, reason="wrong_type", why=why))
    try:
        request = parse(op.request, fields, document, op.document_field)
    except ParseError as error:
        return refused(
            request_invalid(op.name, error.reason, field=error.field or "", expected=error.expected)
        )
    try:
        out = op.local(request)
    except Exception as error:
        line = {"event": "fault", "request_id": rid, "fault": type(error).__name__}
        _LOG.error(json.dumps(line, sort_keys=True), exc_info=error)
        return refused(edge_refusal("INTERNAL_ERROR", op.name))
    if isinstance(out, Refusal):
        out = (out,)
    if isinstance(out, tuple) and out and all(isinstance(item, Refusal) for item in out):
        if any(item.code in EDGE_CODES for item in out):
            return refused(edge_refusal("INTERNAL_ERROR", op.name))
        return refused(*out)
    return DispatchResult(request_id=rid, reply=out, refusals=())
