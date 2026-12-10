"""Construct compiler operation refusals using their registered definitions."""

from mission_control.application.edge.edge_codes import fingerprint
from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.engine.compiler.findings import Refusal, Remedy
from mission_control.domain.engine.compiler.manifest_types import JsonPointer
from mission_control.domain.engine.compiler.registry.compiler_registries import CompilerRegistries


def operation_refusal(
    registries: CompilerRegistries,
    code: str,
    reason: str | None = None,
    where: str = "",
    document: Hash | None = None,
    why: str | None = None,
) -> Refusal:
    entry = registries.entry(code)
    if entry.kind is None or entry.retry_safe is None:
        raise ValueError(f"{code} is not a refusal")
    what = entry.meaning
    remedy = entry.what_to_change
    if code == "WORLD_UNAVAILABLE":
        what = {
            "catalog": "The catalog could not be read.",
            "provider_table": "The Provider table could not be read.",
            "lookup": "A registered lookup could not be read.",
            "changing": "The catalog generation or table version changed on every attempt.",
        }[str(reason)]
        why = "Compile needs one catalog generation and one provider table version."
        remedy = "The World reader tried three times. MCP and missionctl repeat the operation."
    return Refusal(
        code,
        reason,
        JsonPointer(where),
        what,
        why or entry.meaning,
        entry.retry_safe,
        Remedy(remedy),
        f"refusal:{code}",
        entry.kind,
        fingerprint(code, reason, where, document),
    )
