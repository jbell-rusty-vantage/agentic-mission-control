"""List the domains whose specs the API and the registry snapshot tool publish, and the agent
tool profiles.

The API and the snapshot tool use the same domain list to bind or publish their operations.
`PROFILES` says what an agent's MCP tool list holds, by role: the installer's `--tool-profile`
expands one to operation names (`materialize.profile_operations`) and writes them on the agent's
principal row; `./dev check surfaces` holds each to the tool-list ceilings.
"""

from collections.abc import Mapping
from types import MappingProxyType

from mission_control.application.access import access_handlers
from mission_control.application.access.access_surface import (
    ACCESS_HOST_CEILING_SHOW,
    ACCESS_REQUEST,
    ACCESS_SECRET_LIST,
)
from mission_control.application.catalog import catalog_handlers
from mission_control.application.control import control_handlers
from mission_control.application.launch import launch_handlers
from mission_control.application.launch.launch_surface import (
    LAUNCH_APPROVAL,
    LAUNCH_PLAN,
    LAUNCH_START,
    LAUNCH_SUBMIT,
)
from mission_control.application.run import run_handlers
from mission_control.application.system import system_handlers
from mission_control.application.workflow import workflow_handlers
from mission_control.domain.surface.operation_spec import Domain, ToolProfile

DOMAINS: tuple[Domain, ...] = (
    catalog_handlers.DOMAIN,
    workflow_handlers.DOMAIN,
    launch_handlers.DOMAIN,
    run_handlers.DOMAIN,
    control_handlers.DOMAIN,
    access_handlers.DOMAIN,
    system_handlers.DOMAIN,
)

# An agent's context window carries its whole tool list all the time, so a composer does not carry
# run-control tools and a watcher no authoring tools. "*" is every tool of the domain an agent may
# call; a tuple names the operations. A profile is never stored: only the names it expands to, on
# the principal row. Grants are immutable, so an operation that joins a domain later reaches an
# agent only when it is installed again under a new name.
_PROFILES = (
    ToolProfile(
        name="composer",
        purpose="finds components, writes a workflow, composes it and submits it for approval",
        domains={
            "catalog": "*",
            "workflow": "*",
            "launch": (LAUNCH_SUBMIT.name, LAUNCH_PLAN.name, LAUNCH_APPROVAL.name),
            "access": (ACCESS_SECRET_LIST.name, ACCESS_HOST_CEILING_SHOW.name),
            "system": "*",
        },
    ),
    ToolProfile(
        name="watcher",
        purpose="reads a run: status, record and outputs; changes nothing",
        domains={"run": "*", "system": "*"},
    ),
    ToolProfile(
        name="operator",
        purpose="starts approved runs, watches them, steers them and asks a person for the rest",
        domains={
            "run": "*",
            "control": "*",
            "launch": (LAUNCH_PLAN.name, LAUNCH_APPROVAL.name, LAUNCH_START.name),
            "access": (ACCESS_REQUEST.name,),
            "system": "*",
        },
    ),
)
PROFILES: Mapping[str, ToolProfile] = MappingProxyType(
    {profile.name: profile for profile in _PROFILES}
)
