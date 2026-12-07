"""The compiler registries with the checks supplied by the current release's owners."""

from mission_control.domain.engine.compiler.registry.compiler_registries import (
    CompilerRegistries,
    registries_of_03,
)


def release_registries(registries: CompilerRegistries | None = None) -> CompilerRegistries:
    # Load owner modules at composition time. They consume the public compiler types.
    from mission_control.domain.agents.agent_checks import (
        AGENT_CODES,
        AgentStageRules,
        CapabilitiesPerProvider,
        FollowsLimits,
        HooksPerProvider,
    )
    from mission_control.domain.agents.agent_fragments import fragments
    from mission_control.domain.catalog.catalog_codes import CATALOG_CODES
    from mission_control.domain.engine.run_codes import RUN_NOT_FOUND
    from mission_control.domain.engine.scheduler.join_reachable import (
        JOIN_REACHABLE,
        JOIN_UNREACHABLE_CODE,
    )
    from mission_control.domain.launch.launch_codes import LAUNCH_CODES
    from mission_control.domain.record.record_codes import RECORD_CODES
    from mission_control.domain.search.provider_checks import (
        PROVIDER_CODES,
        PROVIDER_MAPPER,
        SESSION_CELLS,
    )
    from mission_control.domain.surface.edge_catalog import compiler_entries

    result = registries_of_03(registries)
    for fragment in fragments():
        result.register_fragment(fragment)
    for code in (
        *compiler_entries(),
        *CATALOG_CODES,
        *AGENT_CODES,
        *PROVIDER_CODES,
        *LAUNCH_CODES,
        *RECORD_CODES,
        RUN_NOT_FOUND,
    ):
        result.register_code(code)
    for check in (
        AgentStageRules(),
        CapabilitiesPerProvider(),
        FollowsLimits(),
        HooksPerProvider(),
    ):
        result.register_check(check)
    result.register_check(SESSION_CELLS)
    result.register_check(PROVIDER_MAPPER)
    result.register_code(JOIN_UNREACHABLE_CODE)
    result.register_check(JOIN_REACHABLE)
    return result
