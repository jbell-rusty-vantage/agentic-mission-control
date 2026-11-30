"""`AGENT_FRAGMENT`: the stand-in for 08's schema fragment of the `agent` kind (03, section 2's
stand-in rows; O-03-20). At build step 2 it holds the instruction only: a stage of the kind `agent`
opens an agent session and must declare an output. 08 replaces it at build step 3.
"""

from __future__ import annotations

from mission_control.domain.engine.compiler.registry.codes import OWNER
from mission_control.domain.engine.compiler.registry.registered_check import StaticFragment

AGENT_FRAGMENT = StaticFragment(
    owner=OWNER,
    applies_to="kind:agent",
    document={
        "type": "object",
        "properties": {"instruction": {"type": "string"}},
    },
    needs_output=True,
    opens_session=True,
)
