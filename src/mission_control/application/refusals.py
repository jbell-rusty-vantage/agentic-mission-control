"""Build operation refusals using the compiler's registered definitions.

The workflow error mapper keeps a factory for the release. Services that supply
their own registries call operation_refusal. Both use the same fingerprint rules.
"""

from mission_control.application.edge.edge_codes import fingerprint
from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.engine.compiler.findings import Refusal, Remedy
from mission_control.domain.engine.compiler.manifest_types import JsonPointer
from mission_control.domain.engine.compiler.registry.compiler_registries import CompilerRegistries

# Select a message for the world read that failed or kept changing.
WORLD_UNAVAILABLE_WHAT = {
    "catalog": "The catalog could not be read.",
    "provider_table": "The Provider table could not be read.",
    "lookup": "A registered lookup could not be read.",
    "changing": "The catalog generation or table version changed on every attempt.",
}
WORLD_UNAVAILABLE_WHY = "Compile needs one catalog generation and one provider table version."
WORLD_UNAVAILABLE_REMEDY = (
    "The World reader tried three times. MCP and missionctl repeat the operation."
)


class RefusalFactory:
    """Make a Refusal for a registered code, with the code's own text and kind.

    Used by: workflow_errors.workflow_refusal, operation_refusal (U05: DraftCompiler, StageFit).
    Calls: CompilerRegistries.entry, edge_codes.fingerprint.
    """

    def __init__(self, registries: CompilerRegistries) -> None:
        self.registries = registries

    def make(
        self,
        code: str,
        *,
        reason: str | None = None,
        where: str = "",
        document: Hash | None = None,
        why: str | None = None,
    ) -> Refusal:
        """Build the registered refusal and fingerprint for this call.

        Args:
            code: a registered refusal code (one with a kind and a retry rule).
            reason: the code's reason word, when it has reasons.
            where: the JSON pointer of what is refused; "" for the whole request.
            document: the hash of the document refused, when there is one (in the fingerprint).
            why: the sentence that says why; the code's meaning when left out.

        Raises:
            ValueError: `code` is registered but is not a refusal.
            RegistryError: `code` is not registered (a defect).
        """
        entry = self.registries.entry(code)
        if entry.kind is None or entry.retry_safe is None:
            raise ValueError(f"{code} is not a refusal")
        what = entry.meaning
        remedy = entry.what_to_change
        if code == "WORLD_UNAVAILABLE":
            what = WORLD_UNAVAILABLE_WHAT[str(reason)]
            why = WORLD_UNAVAILABLE_WHY
            remedy = WORLD_UNAVAILABLE_REMEDY
        return Refusal(
            code=code,
            reason=reason,
            where=JsonPointer(where),
            what=what,
            why=why or entry.meaning,
            retry_safe=entry.retry_safe,
            remedy=Remedy(remedy),
            see=f"refusal:{code}",
            kind=entry.kind,
            fingerprint=fingerprint(code, reason, where, document),
        )


def operation_refusal(
    registries: CompilerRegistries,
    code: str,
    reason: str | None = None,
    where: str = "",
    document: Hash | None = None,
    why: str | None = None,
) -> Refusal:
    """The old form of RefusalFactory.make, kept until its last caller is moved (SPEC §8.5)."""
    return RefusalFactory(registries).make(
        code, reason=reason, where=where, document=document, why=why
    )
