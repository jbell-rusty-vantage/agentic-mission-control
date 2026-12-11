"""System: is Mission Control up, and which release and contract is it serving?

The question this domain answers: "Is Mission Control up, and who am I to it?" The usual first call
of any session. One operation today; it is its own domain so that "the installation itself" has a
home that is none of the six others (a future `system_whoami` or `system_operations` lands here).
"""

from mission_control.application.edge.show_status import ShowStatusReply, ShowStatusRequest
from mission_control.domain.surface.edge_catalog import EDGE_OWNER
from mission_control.domain.surface.edge_types import Hash
from mission_control.domain.surface.operation_spec import (
    Example,
    OperationSpec,
    Rendered,
    TodayFacts,
)


def render_status(reply: ShowStatusReply) -> Rendered:
    """Summarize the installation release, registry and service reachability."""
    down = [name for name, reachable in reply.reachable.items() if not reachable]
    headline = (
        "Mission Control is up" if not down else f"Mission Control is degraded: {', '.join(down)}"
    )
    lines = (
        f"release {reply.release} (oldest client served: {reply.oldest_client})",
        f"database contract {reply.contract_version or 'unknown'}",
        "reachable: "
        + ", ".join(
            f"{name} {'yes' if reachable else 'NO'}" for name, reachable in reply.reachable.items()
        ),
        f"registry {reply.registry_hash}",
        "production" if reply.production else "not production (scripted models allowed)",
    )
    return Rendered(headline, lines, ("catalog_orient",))


SYSTEM_STATUS = OperationSpec(
    name="system_status",
    title="Mission Control status",
    today="show_status",
    today_facts=TodayFacts(
        owner=EDGE_OWNER,
        group="find_and_author",
        summary=(
            "Report this Mission Control's release, the oldest client it serves, and which stores "
            "it can reach."
        ),
    ),
    mode="read",
    request=ShowStatusRequest,
    reply=ShowStatusReply,
    callers=frozenset({"person", "agent"}),
    surfaces=frozenset({"api", "cli", "mcp"}),
    summary="Report this Mission Control's release, the oldest client it serves, and which stores "
    "it can reach.",
    use_when="First call of a session, or when another call fails with *_UNAVAILABLE.",
    effect="reads",
    render=render_status,
    stores=("functions.contract_version",),
    services=("temporal", "custody"),
    features=("mc.observe-explain",),
    examples=(
        Example(
            "Status on the local stack",
            {},
            reply=ShowStatusReply(
                "dev",
                "dev",
                Hash("sha256:" + "0" * 64),
                "2.0.1",
                {"database": True, "temporal": True, "object_storage": True},
                False,
            ),
        ),
    ),
)

SPECS = (SYSTEM_STATUS,)
