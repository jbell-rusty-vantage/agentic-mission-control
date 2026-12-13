"""Defect: an import reads a place no source names, shares one request id, or admits an agent's.

catalog_import reads only configured sources, puts each item under its own request id (one audit
row each), and admits nothing an agent imports (U20).
"""

from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID

import pytest

from mission_control.adapters.local.import_sources import LocalImportSources
from mission_control.application.catalog.catalog_surface import ImportRequest
from mission_control.application.catalog.importing import CatalogImport
from mission_control.application.ports.catalog_port import CatalogRefused, PutResult
from mission_control.application.ports.import_source_port import SourceUnreadable
from mission_control.domain.catalog.import_plan import item_request_id
from mission_control.domain.surface.edge_types import (
    Actor,
    CallContext,
    PrincipalId,
    PrincipalKind,
    TenantId,
)

SKILL = "---\nname: {id}\ndescription: A skill of the test source.\n---\nRead only.\n"


def write_source(folder: Path, skills: dict[str, dict[str, bytes]]) -> Path:
    """A `knowledge-skill-catalog/v2` folder of the given skills, and a sources file naming it."""
    entries = []
    (folder / "skills").mkdir(parents=True, exist_ok=True)
    for skill_id, files in skills.items():
        for name, data in files.items():
            path = folder / "skills" / skill_id / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        entries.append(f'{{"id": "{skill_id}", "version": "1.0.0", "path": "{skill_id}/SKILL.md"}}')
    manifest = '{"schemaVersion": "knowledge-skill-catalog/v2", "skills": [' + ", ".join(entries)
    (folder / "skills" / "manifest.json").write_text(manifest + "]}", encoding="utf-8")
    sources = folder / "import-sources.toml"
    sources.write_text(
        '[test_source]\nformat = "knowledge-skill-catalog/v2"\nskills = "skills"\n'
        'collection = "test-collection"\n',
        encoding="utf-8",
    )
    return sources


@dataclass
class Store:
    """The put of ItemStore, remembered: the request id and document of each item."""

    puts: list[tuple[str, bytes]] = field(default_factory=list)

    async def put(self, call: CallContext, document: bytes) -> PutResult:
        created = all(document != seen for _, seen in self.puts)
        self.puts.append((call.request_id, document))
        return PutResult(ref="skill:x@1", hash="sha256:0", generation="7", created=created)  # type: ignore[arg-type]


def caller(kind: PrincipalKind) -> CallContext:
    me = PrincipalId(UUID(int=2))
    return CallContext(
        TenantId(UUID(int=1)),
        "local",
        me,
        (Actor(me, kind),),
        {},
        "req-1",
        "api",
        None,
    )


async def test_an_agent_imports_each_skill_under_its_own_request_id(tmp_path: Path) -> None:
    sources = LocalImportSources.load(
        write_source(
            tmp_path,
            {
                "alpha": {"SKILL.md": SKILL.format(id="alpha").encode()},
                "beta": {"SKILL.md": SKILL.format(id="beta").encode(), "logo.png": b"\x89PNG\xff"},
            },
        )
    )
    store = Store()
    imports = CatalogImport(store, sources, production=False)  # type: ignore[arg-type]
    reply = await imports.import_source(caller("agent"), ImportRequest(source="test_source"))
    assert [(line.ref, line.outcome) for line in reply.lines] == [
        ("skill:alpha@1.0.0", "put"),
        ("skill:beta@1.0.0", "refused"),
    ]
    assert reply.lines[1].reason == "skill_file: logo.png is not UTF-8 text"
    assert not reply.admitted and reply.collection == "test-collection"
    assert [request_id for request_id, _ in store.puts] == [
        item_request_id("req-1", "skill:alpha@1.0.0")
    ]
    assert b'"source":{"collection":"test-collection"}' in store.puts[0][1]
    again = await imports.import_source(caller("agent"), ImportRequest(source="test_source"))
    assert (again.put, again.unchanged, again.refused) == (0, 1, 1)


async def test_a_dry_run_writes_nothing_and_names_ids_the_source_lacks(tmp_path: Path) -> None:
    sources = LocalImportSources.load(
        write_source(tmp_path, {"alpha": {"SKILL.md": SKILL.format(id="alpha").encode()}})
    )
    store = Store()
    imports = CatalogImport(store, sources, production=False)  # type: ignore[arg-type]
    reply = await imports.import_source(
        caller("person"),
        ImportRequest(source="test_source", items=("alpha", "gamma"), dry_run=True),
    )
    assert [(line.ref, line.outcome, line.code) for line in reply.lines] == [
        ("skill:alpha@1.0.0", "would_put", None),
        ("skill:gamma", "refused", "ITEM_NOT_FOUND"),
    ]
    assert store.puts == [] and reply.would_put == 1


async def test_a_source_not_configured_is_refused_naming_the_configured_ones(
    tmp_path: Path,
) -> None:
    sources = LocalImportSources.load(write_source(tmp_path, {}))
    imports = CatalogImport(Store(), sources, production=False)  # type: ignore[arg-type]
    with pytest.raises(CatalogRefused) as refused:
        await imports.import_source(caller("agent"), ImportRequest(source="somewhere_else"))
    assert (refused.value.code, refused.value.reason) == ("IMPORT_SOURCE_UNKNOWN", "not_configured")
    assert refused.value.detail["explain"] == "Configured sources: test_source."
    assert LocalImportSources.load(None).names() == ()


async def test_a_manifest_of_another_format_is_unreadable(tmp_path: Path) -> None:
    sources = LocalImportSources.load(write_source(tmp_path, {}))
    (tmp_path / "skills" / "manifest.json").write_text('{"schemaVersion": "v3"}', encoding="utf-8")
    with pytest.raises(SourceUnreadable):
        await sources.offer("test_source")


async def test_a_manifest_id_cannot_lead_out_of_the_skills_folder(tmp_path: Path) -> None:
    write_source(tmp_path, {})
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / "SKILL.md").write_text(SKILL.format(id="outside"), encoding="utf-8")
    (tmp_path / "skills" / "manifest.json").write_text(
        '{"schemaVersion": "knowledge-skill-catalog/v2",'
        ' "skills": [{"id": "../outside", "version": "1"}]}',
        encoding="utf-8",
    )
    sources = LocalImportSources.load(tmp_path / "import-sources.toml")
    offer = await sources.offer("test_source")
    assert offer is not None and dict(offer.skills[0].files) == {}


def test_a_sources_file_with_an_unknown_format_or_key_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "import-sources.toml"
    path.write_text('[s]\nformat = "other/v1"\nskills = "x"\ncollection = "c"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="has no reader"):
        LocalImportSources.load(path)
    path.write_text('[s]\nformat = "knowledge-skill-catalog/v2"\nskills = "x"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="needs exactly"):
        LocalImportSources.load(path)
