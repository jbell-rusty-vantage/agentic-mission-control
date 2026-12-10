"""Map an unavailable compiler world to the registered workflow refusal."""

from functools import cache

from mission_control.application.catalog.catalog_errors import CATALOG_ERROR_TYPES, catalog_refusal
from mission_control.application.refusals import RefusalFactory
from mission_control.application.workflow.world_reader import WorldUnavailable
from mission_control.domain.engine.compiler.registry.release_registries import release_registries
from mission_control.domain.surface.edge_types import Refusal, Refused


def workflow_refusal(error: Exception) -> Refusal | tuple[Refusal, ...]:
    """Turn the workflow domain's expected exception into the refusal its caller receives.

    WorldUnavailable: the catalog, the provider table or a registered lookup could not be read at
    one generation, so nothing was compiled. WORLD_UNAVAILABLE is a passing refusal: MCP and
    missionctl send the same call again.
    """
    if isinstance(error, CATALOG_ERROR_TYPES):
        return catalog_refusal(error)
    if isinstance(error, Refused):
        return error.refusals
    if not isinstance(error, WorldUnavailable):
        raise TypeError(f"workflow_refusal maps WorldUnavailable, not {error!r}")
    return _release_refusals().make("WORLD_UNAVAILABLE", reason=error.reason)


@cache
def _release_refusals() -> RefusalFactory:
    """One factory over this release's registries, built the first time an error is mapped.

    Domain.to_refusal is a plain function with no services (U02's MappedHandler calls it), so it
    cannot be handed the API's factory; the registries are the release's either way.
    """
    return RefusalFactory(release_registries())
