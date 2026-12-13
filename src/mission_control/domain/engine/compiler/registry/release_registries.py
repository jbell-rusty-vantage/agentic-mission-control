"""The compiler registries with the checks supplied by the current release's owners."""

from mission_control.domain.engine.compiler.knowledge_contracts import (
    KnowledgeCatalog,
    register_knowledge,
)
from mission_control.domain.engine.compiler.registry.compiler_registries import (
    CompilerRegistries,
    registries_of_03,
)


def release_registries(
    registries: CompilerRegistries | None = None,
    *,
    dynamic_stages: bool = True,
    knowledge: KnowledgeCatalog | None = None,
) -> CompilerRegistries:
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
    from mission_control.domain.engine.compiler.transfer_contracts import (
        EXPORTS,
        TRANSFER_CODES,
        TransferContracts,
    )
    from mission_control.domain.engine.control_codes import CONTROL_CODES
    from mission_control.domain.engine.run_codes import RUN_NOT_FOUND
    from mission_control.domain.engine.scheduler.join_reachable import (
        JOIN_REACHABLE,
        JOIN_UNREACHABLE_CODE,
    )
    from mission_control.domain.launch.launch_codes import LAUNCH_CODES, PUBLISH_CODES
    from mission_control.domain.record.record_codes import RECORD_CODES
    from mission_control.domain.sandbox.sandbox_checks import (
        SANDBOX_CODES,
        KeysPerProvider,
        SandboxRules,
    )
    from mission_control.domain.sandbox.sandbox_fragments import SANDBOX_FRAGMENT
    from mission_control.domain.search.provider_checks import (
        PROVIDER_CODES,
        PROVIDER_MAPPER,
        SESSION_CELLS,
    )
    from mission_control.domain.surface.edge_catalog import compiler_entries

    result = registries_of_03(registries)
    from mission_control.domain.engine.compiler.input_budget import (
        CONTEXT,
        INLINE,
        RUN_MONEY,
        InputBudget,
    )
    from mission_control.domain.engine.compiler.loop_contracts import register_loops
    from mission_control.domain.engine.compiler.map_contracts import register_maps

    if dynamic_stages:
        from mission_control.domain.agents.subagent_fragments import ROSTER
        from mission_control.domain.engine.compiler.call_contracts import (
            CALL,
            CALL_INTERFACE,
            CallInterface,
        )
        from mission_control.domain.engine.compiler.compile_types import KindEntry

        result.register_fragment(ROSTER)
        result.register_kind(KindEntry("call", CALL.owner, True))
        result.register_fragment(CALL)
        result.register_code(CALL_INTERFACE)
        result.register_check(CallInterface())
        register_loops(result)
        register_maps(result)
        if knowledge is not None:
            register_knowledge(result, knowledge)
        result.register_fragment(CONTEXT)
        result.register_fragment(RUN_MONEY)
        result.register_code(INLINE)
        result.register_check(InputBudget())
    for fragment in fragments(judges=dynamic_stages):
        result.register_fragment(fragment)
    result.register_fragment(EXPORTS)
    result.register_fragment(SANDBOX_FRAGMENT)
    for code in (
        *compiler_entries(),
        *CATALOG_CODES,
        *AGENT_CODES,
        *PROVIDER_CODES,
        *LAUNCH_CODES,
        *PUBLISH_CODES,
        *RECORD_CODES,
        *TRANSFER_CODES,
        *SANDBOX_CODES,
        RUN_NOT_FOUND,
        *CONTROL_CODES,
    ):
        result.register_code(code)
    for check in (
        AgentStageRules(judges=dynamic_stages),
        CapabilitiesPerProvider(),
        FollowsLimits(),
        HooksPerProvider(),
        TransferContracts(),
        SandboxRules(),
        KeysPerProvider(),
    ):
        result.register_check(check)
    result.register_check(SESSION_CELLS)
    result.register_check(PROVIDER_MAPPER)
    result.register_code(JOIN_UNREACHABLE_CODE)
    result.register_check(JOIN_REACHABLE)
    return result
