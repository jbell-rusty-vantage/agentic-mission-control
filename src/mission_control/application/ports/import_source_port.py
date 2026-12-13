"""Where catalog_import's sources are: the skills each configured source offers, by name.

A caller names a source, never a path or an address: the installation configures each source
(the sources file, `MC_IMPORT_SOURCES_FILE`), and the adapter reads it. A caller who could name
any place could make the server read it.

Used by: CatalogImport (application/catalog/importing.py).
Implemented by: LocalImportSources (adapters/local/import_sources.py).
"""

from dataclasses import dataclass
from typing import Protocol

from mission_control.domain.catalog.import_plan import OfferedSkill


@dataclass(frozen=True, kw_only=True)
class SourceOffer:
    """What one configured source offers now.

    `format` is what the source says of itself (e.g. `knowledge-skill-catalog/v2`); `collection`
    is the collection its items name in `source`.
    """

    name: str
    format: str
    collection: str
    skills: tuple[OfferedSkill, ...]


class SourceUnreadable(Exception):
    """A configured source whose files cannot be read now (missing, or not its format)."""

    def __init__(self, name: str, why: str) -> None:
        super().__init__(f"{name}: {why}")
        self.name = name
        self.why = why


class ImportSourcePort(Protocol):
    """The sources this installation is configured with, and what each offers."""

    def names(self) -> tuple[str, ...]:
        """The configured sources' names, sorted."""
        ...

    async def offer(self, name: str) -> SourceOffer | None:
        """Read what the source offers now; None for a name no source has.

        Raises:
            SourceUnreadable: The source is configured but its files cannot be read.
        """
        ...
