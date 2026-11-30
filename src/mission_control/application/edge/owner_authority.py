"""`OwnerAuthority`, the authority resolver of build steps 1 and 2 (01, 7.5).

A stand-in (01, 2.4): every principal the verifier accepts is the owner, or at step 2 the agent that
acts for the owner, and holds the owner's grant. It ends at build step 3, when 22's resolver reads
grant rows (O-01-3).
"""

from __future__ import annotations

from collections.abc import Mapping

from mission_control.application.edge.request_verifier import PrincipalRow
from mission_control.domain.surface.edge_types import JsonValue, PrincipalId


class OwnerAuthority:
    async def resolve(self, row: PrincipalRow, subject: PrincipalId) -> Mapping[str, JsonValue]:
        return {"grant": "owner"}
