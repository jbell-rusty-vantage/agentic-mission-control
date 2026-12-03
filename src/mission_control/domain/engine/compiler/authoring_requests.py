"""The request documents shared by the generated authoring surfaces (03, 12.2)."""

from dataclasses import dataclass
from uuid import UUID

from mission_control.domain.engine.compiler.compile_types import ValidateResult
from mission_control.domain.engine.compiler.compiler import Compiler
from mission_control.domain.engine.compiler.registry.release_registries import release_registries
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
    return compiler.validate(request.manifest)
