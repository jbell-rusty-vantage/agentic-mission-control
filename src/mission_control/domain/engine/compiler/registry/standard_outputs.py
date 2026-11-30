"""`AGENT_STANDARD_OUTPUTS`: the stand-in for 13's contracts of the three standard outputs of an
`agent` stage (03, section 2's stand-in rows; 7.3). Until 13 registers its own at build step 4, each
is `text`, not required, with no media type, no schema, no facts and no checks; `max_bytes` none
means
the transfer profile's inline limit, which pass 9 gives (A4).
"""

from __future__ import annotations

from mission_control.domain.engine.compiler.compile_types import Address, ResolvedOutputContract


def _placeholder(name: str) -> ResolvedOutputContract:
    return ResolvedOutputContract(
        stage=Address(""),
        name=name,
        profile=None,
        form="text",
        schema=None,
        media_type=None,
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


AGENT_STANDARD_OUTPUTS = tuple(_placeholder(name) for name in ("notes", "trace", "answers"))
