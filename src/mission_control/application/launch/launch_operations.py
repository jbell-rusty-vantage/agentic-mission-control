"""Declare revoke_principal on the launch gate until the access domain takes ownership."""

from typing import TYPE_CHECKING

from mission_control.domain.launch.launch_types import RevokePrincipalReply, RevokePrincipalRequest
from mission_control.domain.surface.edge_types import OperationEntry

if TYPE_CHECKING:
    from mission_control.application.launch.launch_gate import LaunchGate


def make_launch_operations(gate: "LaunchGate") -> tuple[OperationEntry, ...]:
    """Bind the remaining principal-revocation operation to the API's launch gate."""
    return (
        OperationEntry(
            name="revoke_principal",
            mode="act",
            principals=frozenset({"person"}),
            person_only=True,
            features=("mc.mission-compose-launch",),
            owner="Launch gate",
            request=RevokePrincipalRequest,
            reply=RevokePrincipalReply,
            summary=(
                "Revokes a principal of your tenant; its credentials are refused from the next "
                "request."
            ),
            group="people",
            surfaces=frozenset({"api", "mcp", "cli"}),
            document_field=None,
            handler=gate.revoke_principal,
        ),
    )
