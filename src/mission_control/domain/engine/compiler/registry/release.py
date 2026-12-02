"""The compiler registries with the checks supplied by the current release's owners."""

from mission_control.domain.engine.compiler.registry.compiler_registries import (
    CompilerRegistries,
    registries_of_03,
)


def release_registries(registries: CompilerRegistries | None = None) -> CompilerRegistries:
    # Load owner modules at composition time. They consume the public compiler types.
    from mission_control.domain.engine.scheduler.join_reachable import (
        JOIN_REACHABLE,
        JOIN_UNREACHABLE_CODE,
    )

    result = registries_of_03(registries)
    result.register_code(JOIN_UNREACHABLE_CODE)
    result.register_check(JOIN_REACHABLE)
    return result
