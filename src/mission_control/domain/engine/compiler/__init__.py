"""The Compiler and the Contract resolver (03, 7.2 and 7.3): pure, over four registries.

A caller imports the public names from here: the compiler and its registries, the one resolver of
the manifest pointer, `judge_cell` and `provider_pointer`, and the types of 5 and 7.6.

Release composition uses release_registries(), which installs 05's join_reachable check before
the first compile. registries_of_03() builds the compiler owner's registries alone.
"""

from mission_control.domain.engine.canonical_json import Hash
from mission_control.domain.engine.compiler.compile_state import LockBodyMissing
from mission_control.domain.engine.compiler.compile_types import (
    Address,
    CatalogItem,
    CatalogSlice,
    Cell,
    CodeEntry,
    CompileMode,
    CompileResult,
    CompileWorld,
    GraphIR,
    KindEntry,
    Lock,
    LockEntry,
    PrincipalId,
    ProviderCells,
    ProviderTableSlice,
    ResolvedGraph,
    ResolvedOutputContract,
    ResolvedStage,
    Schema,
    StageCellsResult,
    TenantId,
    ValidateResult,
    WorldNeed,
    WorldRead,
)
from mission_control.domain.engine.compiler.compiler import Compiler
from mission_control.domain.engine.compiler.contracts.contract_resolver import ContractResolver
from mission_control.domain.engine.compiler.findings import (
    DraftFinding,
    Edit,
    OpenItem,
    Refusal,
    Remedy,
    Warning,  # noqa: A004 (5.9's name)
    encode_remedy,
    write_detail,
)
from mission_control.domain.engine.compiler.manifest_pointer import (
    PointerError,
    apply_edit,
    resolve_pointer,
)
from mission_control.domain.engine.compiler.manifest_types import JsonPointer, Manifest, Ref
from mission_control.domain.engine.compiler.registry.compiler_registries import (
    CompilerRegistries,
    RegistrationError,
    RegistryError,
    registries_of_03,
)
from mission_control.domain.engine.compiler.registry.release_registries import release_registries
from mission_control.domain.engine.compiler.stage_cells import judge_cell, provider_pointer

__all__ = [
    "Address",
    "CatalogItem",
    "CatalogSlice",
    "Cell",
    "CodeEntry",
    "CompileMode",
    "CompileResult",
    "CompileWorld",
    "Compiler",
    "CompilerRegistries",
    "ContractResolver",
    "DraftFinding",
    "Edit",
    "GraphIR",
    "Hash",
    "JsonPointer",
    "KindEntry",
    "Lock",
    "LockBodyMissing",
    "LockEntry",
    "Manifest",
    "OpenItem",
    "PointerError",
    "PrincipalId",
    "ProviderCells",
    "ProviderTableSlice",
    "Ref",
    "Refusal",
    "RegistrationError",
    "RegistryError",
    "Remedy",
    "ResolvedGraph",
    "ResolvedOutputContract",
    "ResolvedStage",
    "Schema",
    "StageCellsResult",
    "TenantId",
    "ValidateResult",
    "Warning",
    "WorldNeed",
    "WorldRead",
    "apply_edit",
    "encode_remedy",
    "judge_cell",
    "provider_pointer",
    "registries_of_03",
    "release_registries",
    "resolve_pointer",
    "write_detail",
]
