"""The dispatcher and CLI tables' one fixed owner, identified by their fixture seed."""

from pathlib import Path

from mission_control.adapters.local.installation_seed import read_seed_file
from mission_control.application.edge.request_verifier import PrincipalRow


class InstallationOwner:
    def __init__(self, path: Path, issuer: str) -> None:
        self.seed = read_seed_file(path)
        self.issuer = issuer

    async def by_subject(self, issuer: str, subject: str) -> PrincipalRow | None:
        if issuer != self.issuer or subject != self.seed.owner_subject:
            return None
        return PrincipalRow(
            self.seed.owner_principal, "person", self.seed.tenant_id, self.seed.application, False
        )
