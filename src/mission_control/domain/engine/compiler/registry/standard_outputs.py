"""Engine-owned optional output contracts for agent stages (chapter 13 §5.3)."""

from __future__ import annotations

from mission_control.domain.engine.compiler.compile_types import Address, ResolvedOutputContract
from mission_control.domain.engine.compiler.manifest_types import Form


def _standard(name: str, form: Form, media: str) -> ResolvedOutputContract:
    return ResolvedOutputContract(
        stage=Address(""),
        name=name,
        profile=None,
        form=form,
        schema=None,
        media_type=media,
        required=False,
        max_bytes=None,
        checks=(),
        digest={},
        facts=(),
        requires=(),
        set_by={
            "form": "built_in",
            "required": "built_in",
            "checks": "built_in",
            "facts": "built_in",
            "requires": "built_in",
        },
        standard=True,
    )


AGENT_STANDARD_OUTPUTS = (
    _standard("notes", "text", "text/markdown"),
    _standard("trace", "structured", "application/json"),
    _standard("answers", "collection", "application/json"),
)
