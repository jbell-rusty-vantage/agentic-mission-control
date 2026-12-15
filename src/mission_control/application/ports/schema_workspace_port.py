"""Where a stage's schema workspace is cut from: the installation's schema scopes, by name.

A stage names a scope, never a path: the installation configures one database contract checkout
(`MC_SCHEMA_WORKSPACE_DIR`) and the adapter cuts the scope's slice from its committed workspace.
The seal keeps the slice in custody and binds its digest; nothing reads the checkout after that.

Used by: prepare_seal (application/launch/seal_preparation.py).
Implemented by: ContractSchemaCutter (adapters/local/contract_schema_cutter.py).
"""

from typing import Protocol


class SchemaSliceUnavailable(Exception):
    """A scope whose slice cannot be cut now (no checkout, no such scope, the cutter failed)."""

    def __init__(self, scope: str, why: str) -> None:
        super().__init__(f"{scope}: {why}")
        self.scope = scope
        self.why = why


class SchemaWorkspacePort(Protocol):
    def scopes(self) -> frozenset[str]:
        """The scopes the installation offers."""
        ...

    async def slice(self, scope: str) -> bytes:
        """The scope's `<contract>-schema-workspace-bundle/1` document, as the cutter wrote it."""
        ...
