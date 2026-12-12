"""Real API and worker fixtures shared by the launch, engine and record acceptance walks."""

import shutil
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from tests.acceptance.launch_walk import MANIFESTS, LaunchWalk, install
from tests.acceptance.test_01_architecture import run_dev
from tests.acceptance.test_03_manifest_and_compiler import FIXTURES


@contextmanager
def configured(seed: Path, holds: Path | None = None) -> Iterator[None]:
    options = ["--set", f"MC_SEED_DIR={seed}"]
    try:
        for process in ("api", "work"):
            extra = ["--set", f"MC_HOLD_DIR={holds}"] if process == "work" and holds else []
            result = run_dev("restart", process, *options, *extra)
            assert result.returncode == 0, result.stderr
        yield
    finally:
        for process in ("api", "work"):
            restored = run_dev("restart", process)
            assert restored.returncode == 0, restored.stderr


def fixture_agent() -> str:
    name = "engine-" + uuid4().hex[:12]
    minted = install("--mint", "--agent", name)
    assert minted.returncode == 0, minted.stderr
    return name


def launch(walk: LaunchWalk, start_id: str | None = None) -> dict:
    seal = walk.submit()
    approved = walk.reply(walk.request("launch_approve", walk.decision(seal), owner=True))
    assert approved["state"] == "approved"
    started = walk.reply(
        walk.request("launch_start", {"run_id": seal["run_id"]}, request_id=start_id)
    )
    assert started["decision_kind"] == "person"
    return {**seal, "start_reply": started}


def wait_for_end(
    walk: LaunchWalk, seal: dict, *, result: str = "completed", accepted: bool = True
) -> dict:
    until = time.monotonic() + 120
    while True:
        view = walk.reply(walk.request("run_show", {"run_id": seal["run_id"]}))
        if view["status"] == "ended":
            assert view["result"] == result and view["accepted"] is accepted, view
            return view
        if view["waiting"].get("person"):
            units = walk.reply(walk.request("run_units", {"run_id": seal["run_id"]}))
            raise AssertionError(f"Scripted run needs intervention: {units}")
        if time.monotonic() >= until:
            raise AssertionError(f"Run did not end within 120 s: {view}")
        time.sleep(0.25)


@contextmanager
def completed_f0() -> Iterator[tuple[LaunchWalk, dict]]:
    with configured(FIXTURES / "seed_f0"):
        walk = LaunchWalk(MANIFESTS / "f0.yaml", {"topic": "agent SDKs"}, fixture_agent())
        seal = launch(walk)
        wait_for_end(walk, seal)
        yield walk, seal


@contextmanager
def held_run(
    ceiling: bool = False, *, hold_name: str | None = None, start_id: str | None = None
) -> Iterator[tuple[LaunchWalk, dict, Path]]:
    with TemporaryDirectory() as folder:
        directory = Path(folder)
        seed = directory / "seed"
        shutil.copytree(FIXTURES / "seed_f0", seed)
        data = Path(__file__).parent / "data/05-engine" / ("ac-4" if ceiling else "ac-1")
        shutil.copyfile(data / "model/default@1.yaml", seed / "model/default@1.yaml")
        hold = "right_running" if ceiling else "scan_seen"
        if hold_name:
            model = seed / "model/default@1.yaml"
            model.write_text(model.read_text().replace(f"name: {hold}", f"name: {hold_name}"))
            hold = hold_name
        manifest_path = data / "ac-4.yaml" if ceiling else MANIFESTS / "f0.yaml"
        release = directory / f"{hold}.release"
        with configured(seed, directory):
            walk = LaunchWalk(manifest_path, {"topic": "agent SDKs"}, fixture_agent())
            seal = launch(walk, start_id)
            try:
                until = time.monotonic() + 120
                while not (directory / f"{hold}.reached").exists():
                    if time.monotonic() >= until:
                        raise AssertionError(f"Run {seal['run_id']} did not reach {hold}")
                    time.sleep(0.2)
                yield walk, seal, release
            finally:
                release.touch()
