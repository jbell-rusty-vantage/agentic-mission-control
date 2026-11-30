"""The two refusals of `mc-db-contract`."""

from __future__ import annotations


class ContractError(Exception):
    """A source, a declaration, a cut or an install is refused.

    The tool prints `mc-db-contract <verb>: <it>`."""


class SchemaVersionError(ContractError):
    """`install` refuses a database that holds another version, naming both (02, 8, the install)."""

    def __init__(self, held: str, asked: str) -> None:
        super().__init__(f"the database holds schema version {held}; {asked} was asked for")
        self.held = held
        self.asked = asked
