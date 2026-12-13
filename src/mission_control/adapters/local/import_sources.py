"""The import sources an installation is configured with, read from local folders.

The sources file (`MC_IMPORT_SOURCES_FILE`, TOML) has one table per source:

    [knowledge_services]
    format = "knowledge-skill-catalog/v2"
    skills = "D:/dev/BellLabs/platform/agent-knowledge-services/skills"
    collection = "knowledge-services"

`format` chooses the reader (`READERS`; a later format adds a reader, not a new port). A relative
`skills` folder is read from the sources file's own folder. The sources file is read once, when
the process starts; each offer reads the source's files anew, so a new skill is offered without a
restart.

Implements: ImportSourcePort (application/ports/import_source_port.py).
"""

import asyncio
import json
import re
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from mission_control.application.ports.import_source_port import SourceOffer, SourceUnreadable
from mission_control.domain.catalog.catalog_items import MAX_DOCUMENT_BYTES
from mission_control.domain.catalog.import_plan import SOURCE_NAME_PATTERN, OfferedSkill
from mission_control.domain.catalog.item_bodies import MAX_SKILL_FILES

SOURCE_NAME = re.compile(SOURCE_NAME_PATTERN)
SKILL_CATALOG_V2 = "knowledge-skill-catalog/v2"
# A skill id is read as a folder name only when it has the skill name's grammar, so a manifest
# cannot lead the reader outside its skills folder.
_SKILL_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_SOURCE_KEYS = frozenset({"format", "skills", "collection"})


@dataclass(frozen=True)
class ConfiguredSource:
    """One table of the sources file: its name, format, skills folder and collection."""

    name: str
    format: str
    skills: Path
    collection: str


def read_skill_catalog(source: ConfiguredSource) -> SourceOffer:
    """Read a `knowledge-skill-catalog/v2` folder: `manifest.json` and each skill's folder.

    Every file under `<skills>/<id>/` is one of the skill's files, as text. A skill whose folder
    holds a file that is not UTF-8, a link out of the folder, more than MAX_SKILL_FILES files or
    more than MAX_DOCUMENT_BYTES is offered with `unread` saying so; the plan refuses that line.

    Raises:
        SourceUnreadable: No manifest, or one that is not this format.
    """
    try:
        manifest = json.loads((source.skills / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as error:
        raise SourceUnreadable(source.name, f"manifest.json cannot be read: {error}") from None
    said = manifest.get("schemaVersion") if isinstance(manifest, dict) else None
    if said != source.format:
        raise SourceUnreadable(source.name, f"manifest.json says {said!r}, not {source.format!r}")
    entries = manifest.get("skills")
    if not isinstance(entries, list) or not all(
        isinstance(entry, dict)
        and isinstance(entry.get("id"), str)
        and isinstance(entry.get("version"), str)
        for entry in entries
    ):
        raise SourceUnreadable(source.name, "manifest.json: each skill needs an id and a version")
    skills = tuple(_offered(source.skills, entry["id"], entry["version"]) for entry in entries)
    return SourceOffer(
        name=source.name, format=source.format, collection=source.collection, skills=skills
    )


def _offered(skills: Path, skill_id: str, version: str) -> OfferedSkill:
    if not _SKILL_ID.fullmatch(skill_id):
        # The plan refuses the ref; nothing is read for an id that is not a folder name.
        return OfferedSkill(id=skill_id, version=version, files={})
    folder = (skills / skill_id).resolve()
    files: dict[str, str] = {}
    size = 0
    paths = sorted(path for path in folder.rglob("*") if not path.is_dir())
    if len(paths) > MAX_SKILL_FILES:
        return _unread(skill_id, version, files, f"{skill_id}/ holds {len(paths)} files")
    for path in paths:
        name = path.relative_to(folder).as_posix()
        if not path.resolve().is_relative_to(folder):
            return _unread(skill_id, version, files, f"{name} links out of {skill_id}/")
        size += path.stat().st_size
        if size > MAX_DOCUMENT_BYTES:
            return _unread(
                skill_id,
                version,
                files,
                f"{skill_id}/ holds more than {MAX_DOCUMENT_BYTES:,} bytes",
            )
        try:
            files[name] = path.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            return _unread(skill_id, version, files, f"{name} is not UTF-8 text")
    return OfferedSkill(id=skill_id, version=version, files=files)


def _unread(skill_id: str, version: str, files: Mapping[str, str], why: str) -> OfferedSkill:
    return OfferedSkill(id=skill_id, version=version, files=dict(files), unread=why)


# A source's format chooses how it is read.
READERS: Mapping[str, Callable[[ConfiguredSource], SourceOffer]] = {
    SKILL_CATALOG_V2: read_skill_catalog,
}


class LocalImportSources:
    """The sources of one sources file, read from local folders.

    Used by: CatalogImport, through ImportSourcePort.
    Built by: the API's composition root, from MC_IMPORT_SOURCES_FILE (none when it is absent).
    """

    def __init__(self, sources: Mapping[str, ConfiguredSource]) -> None:
        self.sources = dict(sources)

    @classmethod
    def load(cls, path: Path | None) -> "LocalImportSources":
        """Read a sources file; no file means no source.

        Raises:
            ValueError: The file is not TOML, or a table lacks a key, has another, names a format
                no reader reads, or its name is not a source name.
        """
        if path is None:
            return cls({})
        tables = tomllib.loads(path.read_text(encoding="utf-8"))
        sources = {}
        for name, table in tables.items():
            if not SOURCE_NAME.fullmatch(name) or not isinstance(table, dict):
                raise ValueError(f"{path}: [{name}] is not a source table")
            if set(table) != _SOURCE_KEYS or not all(isinstance(v, str) for v in table.values()):
                raise ValueError(
                    f"{path}: [{name}] needs exactly the texts format, skills and collection"
                )
            if table["format"] not in READERS:
                raise ValueError(f"{path}: [{name}] format {table['format']!r} has no reader")
            sources[name] = ConfiguredSource(
                name=name,
                format=table["format"],
                skills=path.parent / table["skills"],
                collection=table["collection"],
            )
        return cls(sources)

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self.sources))

    async def offer(self, name: str) -> SourceOffer | None:
        source = self.sources.get(name)
        if source is None:
            return None
        # The reader reads files: off the event loop, so other calls go on meanwhile.
        return await asyncio.to_thread(READERS[source.format], source)
