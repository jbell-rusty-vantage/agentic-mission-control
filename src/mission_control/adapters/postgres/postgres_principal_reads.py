"""Installation-scoped principal lookup for request verification (04 section 7.5)."""

from mission_control.adapters.postgres.scope import LoginPool
from mission_control.adapters.postgres.wrappers.functions import find_principal
from mission_control.application.edge.request_verifier import PrincipalRow


class PostgresPrincipalReads:
    def __init__(self, pool: LoginPool) -> None:
        self.pool = pool

    async def by_subject(self, issuer: str, subject: str) -> PrincipalRow | None:
        rows = await find_principal(self.pool, issuer, subject)
        if not rows:
            return None
        (row,) = rows
        return PrincipalRow(
            row["id"],
            row["kind"],
            row["tenant_id"],
            row["application"],
            row["revoked"],
            tuple(row["operations"]) if row["operations"] is not None else None,
        )
