"""The request documents shared by the generated authoring surfaces (03, 12.2)."""

from collections.abc import Iterable
from dataclasses import dataclass, replace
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
    manifest: bytes


@dataclass(frozen=True)
class CheckRequest:
    manifest: bytes
    workflow_id: UUID | None = None


def validate_manifest(request: ValidateRequest) -> ValidateResult:
    compiler = Compiler(release_registries(), CelExpressionEvaluator())
    result = compiler.validate(request.manifest)
    pointers = [*(r.where for r in result.refusals), *(i.where for i in result.open_items)]
    return replace(result, locations=source_locations(request.manifest, pointers))


def source_locations(manifest: bytes, pointers: Iterable[str]) -> tuple[SourceLocation, ...]:
    """The line and column of each distinct pointer in the manifest's text, in first-seen order;
    none when the text does not parse (its refusal already names the line)."""
    parsed = read_document(manifest)
    if not isinstance(parsed, ParsedDocument):
        return ()
    out: list[SourceLocation] = []
    for pointer in dict.fromkeys(pointers):
        at = locate(parsed.value, parsed.positions, pointer)
        if at is not None:
            out.append(SourceLocation(JsonPointer(pointer), *at))
    return tuple(out)
