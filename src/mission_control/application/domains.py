"""List the domains whose specs the API and the registry snapshot tool publish.

The API and the snapshot tool use the same domain list to bind or publish their operations.
"""

from mission_control.application.access import access_handlers
from mission_control.application.catalog import catalog_handlers
from mission_control.application.control import control_handlers
from mission_control.application.launch import launch_handlers
from mission_control.application.run import run_handlers
from mission_control.application.system import system_handlers
from mission_control.application.workflow import workflow_handlers
from mission_control.domain.surface.operation_spec import Domain

DOMAINS: tuple[Domain, ...] = (
    catalog_handlers.DOMAIN,
    workflow_handlers.DOMAIN,
    launch_handlers.DOMAIN,
    run_handlers.DOMAIN,
    control_handlers.DOMAIN,
    access_handlers.DOMAIN,
    system_handlers.DOMAIN,
)
