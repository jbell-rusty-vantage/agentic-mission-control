"""The request documents shared by the generated authoring surfaces (03, 12.2)."""

from collections.abc import Iterable
from dataclasses import dataclass, replace
from functools import cache
from uuid import UUID

from mission_control.domain.engine.compiler.compile_types import SourceLocation, ValidateResult
from mission_control.domain.engine.compiler.compiler import Compiler
from mission_control.domain.engine.compiler.manifest_pointer import locate
from mission_control.domain.engine.compiler.manifest_types import JsonPointer
from mission_control.domain.engine.compiler.registry.release_registries import release_registries
from mission_control.domain.engine.compiler.yaml_document import ParsedDocument, read_document
from mission_control.domain.engine.expressions import CelExpressionEvaluator


@dataclass(frozen=True)
class ValidateRequest:
    """Manifest bytes for validation without a catalog."""

    manifest: bytes


@dataclass(frozen=True)
class CheckRequest:
    """Manifest and optional workflow identity for a catalog-backed check."""

    manifest: bytes
    workflow_id: UUID | None = None


def validate_manifest(compiler: Compiler, manifest: bytes) -> ValidateResult:
    """Check a manifest's schema, structure and expressions with no catalog, and place each finding.

    Args:
        compiler: Configured compiler used by the caller.
        manifest: Workflow manifest bytes.

    Returns:
        Offline findings with their source locations.
    """
    result = compiler.validate(manifest)
    pointers = [
        *(finding.where for finding in result.refusals),
        *(item.where for item in result.open_items),
    ]
    return replace(result, locations=source_locations(manifest, pointers))


def validate_offline(request: ValidateRequest) -> ValidateResult:
    """missionctl's offline `validate`: one compiler for the process, built on the first call."""
    return validate_manifest(_offline_compiler(), request.manifest)


@cache
def _offline_compiler() -> Compiler:
    """The one compiler of a missionctl process (W7); the API process uses its own."""
    return Compiler(release_registries(), CelExpressionEvaluator())


def source_locations(manifest: bytes, pointers: Iterable[str]) -> tuple[SourceLocation, ...]:
    """The line and column of each distinct pointer in the manifest's text, in first-seen order;
    none when the text does not parse (its refusal already names the line)."""
    parsed = read_document(manifest)
    if not isinstance(parsed, ParsedDocument):
        return ()
    locations: list[SourceLocation] = []
    for pointer in dict.fromkeys(pointers):
        place = locate(parsed.value, parsed.positions, pointer)
        if place is not None:
            locations.append(SourceLocation(JsonPointer(pointer), *place))
    return tuple(locations)
