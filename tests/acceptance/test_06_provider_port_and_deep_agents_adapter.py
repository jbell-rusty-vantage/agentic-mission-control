"""Real provider acceptance on the local PostgreSQL, Temporal and Blob stack."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import sleep
from uuid import UUID

import pytest
import yaml
from tests.acceptance import provider_walks
from tests.acceptance.engine_walk import completed_f0
from tests.acceptance.provider_resume_walks import crash_walk
from tests.acceptance.test_01_architecture import ROOT, read_env, run_dev, stack_module
from tests.acceptance.test_03_manifest_and_compiler import FIXTURES
from tests.conformance.deep_agents.adapter.sdk_cases import verify_sdk_cases
from tests.conformance.deep_agents.case_sets import run_case
from tests.conformance.deep_agents.checkpoint_cases import checkpoint_groups
from tests.conformance.deep_agents.configured_cells import CELLS, qualify
from tests.conformance.deep_agents.crash_cells import verify_crash_cells
from tests.conformance.deep_agents.drive_kinds import verify_drive_kinds
from tests.conformance.deep_agents.environment_case import verify_environment
from tests.conformance.deep_agents.package_cases import verify_package
from tests.conformance.deep_agents.record_fixture import real_provider
from tests.conformance.deep_agents.session_refusals import verify_session_refusals
from tests.conformance.deep_agents.upstream_saver import verify_upstream_saver
from tests.conformance.deep_agents.worker_cells import verify_worker_cells

from mission_control.domain.engine.unit_wire import UnitRef
from mission_control_db_contract.disposable import find_generated_folder

CRITERIA = ("AC-1", "AC-2", "AC-3", "AC-4", "AC-5", "AC-6", "AC-7", "AC-8", "AC-9")


def test_ac_7_production_refuses_scripted_model():
    env = read_env()
    log = find_generated_folder(ROOT) / "logs/api.log"
    offset = log.stat().st_size if log.exists() else 0
    seed = FIXTURES / "seed_f0"
    stack = stack_module()
    bind = env[stack.PROCESSES["api"][1]]
    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(
                run_dev,
                "restart",
                "api",
                "--set",
                "MC_PRODUCTION=true",
                "--set",
                f"MC_SEED_DIR={seed}",
            )
            old_service_stopped = False
            while not future.done():
                answering = stack.is_health_answering(bind)
                if old_service_stopped:
                    assert not answering
                old_service_stopped |= not answering
                sleep(0.05)
            restarted = future.result()
        assert restarted.returncode == 1, restarted.stderr
        assert not stack.is_health_answering(bind)
        with log.open("rb") as stream:
            stream.seek(offset)
            envelopes = [
                json.loads(line)
                for line in stream
                if line.startswith(b"{") and b'"refusals"' in line
            ]
        (envelope,) = envelopes
        (refusal,) = envelope["refusals"]
        assert refusal["code"] == "SCRIPTED_MODEL_REFUSED"
        assert refusal["what"].startswith("api") and "scripted_model" in refusal["what"]
    finally:
        restored = run_dev("restart", "api")
        assert restored.returncode == 0, restored.stderr


def test_ac_7_provider_and_checkpoint_conformance():
    with completed_f0() as (walk, seal):
        tenant = yaml.safe_load(Path(walk.env["MC_INSTALLATION_FILE"]).read_bytes())["tenant"]
        unit = UnitRef(UUID(tenant["id"]), tenant["application"], UUID(seal["run_id"]), "scan", 1)

        async def exercise():
            await verify_environment(unit, 12920)
            async with real_provider(walk.env, unit) as fixture:
                await verify_package(fixture, 12922, run_case)
                await verify_drive_kinds(fixture)
                await verify_upstream_saver(fixture, 12895)
                assert await verify_worker_cells(walk, fixture) == [
                    "open_reference",
                    "return_code_change",
                    "continue_workspace",
                    "receive_files",
                    "return_structured",
                    "return_files",
                    "submit_tool",
                    "instruction_channel",
                    "usage_reported",
                    "session_log",
                    "two_drivers",
                ]
                assert await checkpoint_groups(fixture) == [
                    "roundtrip",
                    "writes",
                    "size",
                    "copy",
                    "driver",
                    "refuse",
                    "tenant",
                ]
                await verify_session_refusals(walk, fixture)
                await verify_sdk_cases(walk, fixture)

        asyncio.run(exercise())


def test_ac_1_f0_records_and_workflows():
    with completed_f0() as (walk, seal):
        provider_walks.verify_f0(walk, seal)


def test_ac_4_repair_turn(tmp_path):
    provider_walks.verify_outcomes(tmp_path, ("ac4",))


def test_ac_5_declined_and_cut_short(tmp_path):
    provider_walks.verify_outcomes(tmp_path, ("ac5a", "ac5b"))


def test_ac_6_fit_on_release():
    provider_walks.verify_fit()


def test_ac_8_builtin_profile_is_replaced(tmp_path):
    provider_walks.verify_profile(tmp_path)


def test_ac_9_tracing_has_no_external_connection():
    provider_walks.verify_tracing()


def test_ac_2_resume_after_model():
    """Kill the worker after the first model reply. Resume the call once and accept F0."""
    crash_walk("ac-2", proofs={})


def test_ac_3_resume_after_tool():
    """Kill the worker after the submit tool replies and verify the recorded call on resume."""
    crash_walk("ac-3")


def test_ac_7_crash_conformance_cells():
    verify_crash_cells()


def test_ac_7_injected_tool_close_loss():
    from tests.conformance.deep_agents.adapter.injected_tool_close_loss.suite import verify

    verify()


@pytest.mark.parametrize("cell", CELLS)
def test_ac_7_configured_worker_cells(cell):
    asyncio.run(qualify(only=cell))
