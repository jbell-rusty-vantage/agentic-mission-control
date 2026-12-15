"""ContractSchemaCutter: cuts a scope's slice with the database contract's own cutter.

The checkout `MC_SCHEMA_WORKSPACE_DIR` names holds the committed workspace (`workspace/`), the
scopes (`workspace-scopes/<scope>.json`) and the cutter (`scripts/schema-workspace/cli.mjs`,
`materialize --format json-bundle`), which renders a scope from the committed IR with no database
and writes the same bytes each time. The cutter is the contract's, so a slice is what the
contract's own tooling and Knowledge Services' `schema_materialize` would give for that scope.
"""

from __future__ import annotations

import asyncio
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from mission_control.application.ports.schema_workspace_port import SchemaSliceUnavailable
from mission_control.domain.sandbox.schema_workspace import SCOPE_PATTERN

CUTTER = Path("scripts") / "schema-workspace" / "cli.mjs"
CUT_SECONDS = 120


class ContractSchemaCutter:
    def __init__(self, root: Path, node: str | None = None) -> None:
        self.root = root
        # Resolved once at start: a version manager's PATH entry can be a link of one shell only.
        found = shutil.which("node")
        self.node = node or (str(Path(found).resolve()) if found else None)

    def scopes(self) -> frozenset[str]:
        folder = self.root / "workspace-scopes"
        if not (self.root / CUTTER).is_file() or not folder.is_dir():
            return frozenset()
        return frozenset(
            f.stem for f in folder.glob("*.json") if re.fullmatch(SCOPE_PATTERN, f.stem)
        )

    async def slice(self, scope: str) -> bytes:
        if scope not in self.scopes():
            raise SchemaSliceUnavailable(scope, "no such scope in the installation's checkout")
        if self.node is None:
            raise SchemaSliceUnavailable(scope, "no `node` on the API's PATH to run the cutter")
        return await asyncio.to_thread(self._cut, scope, self.node)

    def _cut(self, scope: str, node: str) -> bytes:
        with tempfile.TemporaryDirectory(prefix="mc-schema-") as folder:
            out = Path(folder) / f"{scope}.json"
            done = subprocess.run(
                [
                    node,
                    str(self.root / CUTTER),
                    "materialize",
                    "--scope",
                    scope,
                    "--format",
                    "json-bundle",
                    "--out",
                    str(out),
                ],
                cwd=self.root,
                capture_output=True,
                timeout=CUT_SECONDS,
                check=False,
            )
            if done.returncode != 0 or not out.is_file():
                tail = done.stderr.decode("utf-8", "replace")[-400:]
                raise SchemaSliceUnavailable(scope, f"the cutter exited {done.returncode}: {tail}")
            return out.read_bytes()
