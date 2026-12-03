"""The Provider table selected at process start (06 §7.5)."""

from dataclasses import replace

from mission_control.application.authoring.authoring_operations import operation_refusal
from mission_control.application.authoring.provider_source import (
    SHIPPED_PROVIDER_TABLE_DIR,
    read_provider_table,
)
from mission_control.application.edge.edge_codes import edge_refusal
from mission_control.bootstrap.process_settings import ProcessSettings
from mission_control.bootstrap.serving import RefusedToStart
from mission_control.domain.engine.compiler.registry.compiler_registries import CompilerRegistries
from mission_control.domain.search.provider_table import ProviderTable, ProviderTableError
from mission_control.domain.surface.edge_types import ProcessName, Refusal


def provider_start_refusal(
    registries: CompilerRegistries, error: ProviderTableError
) -> RefusedToStart:
    if error.code == "INTERNAL_ERROR":
        return RefusedToStart(edge_refusal("INTERNAL_ERROR", "provider table"))
    reason = None if error.code == "PROVIDER_TABLE_MISMATCH" else error.reason
    refusal = operation_refusal(registries, error.code, reason, error.key, why=str(error))
    return RefusedToStart(refusal)


def configured_table(
    process: ProcessName, settings: ProcessSettings, registries: CompilerRegistries
) -> ProviderTable:
    directory = settings.path("MC_PROVIDER_TABLE_DIR")
    if not directory.is_dir():
        raise RefusedToStart(
            edge_refusal(
                "REQUEST_INVALID",
                process,
                reason="wrong_type",
                why_key="setting_wrong_type",
                setting="MC_PROVIDER_TABLE_DIR",
                expected="a directory",
            )
        )
    try:
        if settings.production and directory.resolve() != SHIPPED_PROVIDER_TABLE_DIR.resolve():
            raise ProviderTableError("PROVIDER_TABLE_INVALID", str(directory), "", "not_release")
        return read_provider_table(directory)
    except ProviderTableError as error:
        raise provider_start_refusal(registries, error) from None


def scripted_model_refusal(process: ProcessName, registries: CompilerRegistries) -> Refusal:
    refusal = operation_refusal(registries, "SCRIPTED_MODEL_REFUSED")
    return replace(refusal, what=f"{process}: scripted_model: {refusal.what}")
