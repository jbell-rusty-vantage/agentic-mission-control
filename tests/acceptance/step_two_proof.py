"""Run the demanding scripted F1 after acceptance and return its HTTP and CLI readback (02 §9.2)."""

import json
import tomllib
from datetime import UTC, datetime
from importlib.metadata import version

import yaml
from tests.acceptance.engine_paths import f1_walk
from tests.acceptance.engine_walk import configured, launch, wait_for_end
from tests.acceptance.provider_walks import opened
from tests.acceptance.record_read_walks import entries
from tests.acceptance.test_01_architecture import ROOT, missionctl
from tests.acceptance.test_03_manifest_and_compiler import FIXTURES
from tools.dev.f1_evidence import OUTPUTS, PINS
from tools.dev.toolchain import run_git

from mission_control.domain.engine.canonical_json import hash_bytes, hash_canonical


def read_record(walk, run, model):
    rows = entries(walk, run)
    cli = missionctl("run", "entries", "--run-id", run, "--json")
    assert cli.returncode == 0, cli.stderr
    first_page = walk.reply(walk.request("run_entries", {"run_id": run}))
    assert first_page["entries"] and json.loads(cli.stdout)["reply"] == first_page
    sessions = {}
    outputs = {}
    model_hash = hash_canonical(model["body"])
    for row in rows:
        stage = row["address"].split("/", 1)[0]
        if row["kind"] == "session_started":
            header = json.loads(opened(walk, run, row))
            assert header["model"] == row["facts"]["model"] == model["ref"]
            assert row["facts"]["pin"] == version("deepagents")
            assert {"part": "model", "where": "model", "hash": model_hash} in header["placements"]
            assert stage not in sessions
            sessions[stage] = {
                **row["facts"],
                "package_pins": header["pins"],
                "model_body_hash": model_hash,
            }
        if row["kind"] == "output_submitted":
            content = opened(walk, run, row)
            name = row["facts"]["name"]
            stage_outputs = outputs.setdefault(stage, {})
            assert name not in stage_outputs and len(content) == row["body"]["size"]
            stage_outputs[name] = {
                "address": row["address"],
                **row["body"],
                "opened_hash": hash_bytes(content),
                "opened_size": len(content),
            }
    assert sessions.keys() == OUTPUTS.keys()
    assert {stage: set(items) for stage, items in outputs.items()} == OUTPUTS
    return {
        "sessions": sessions,
        "outputs": outputs,
        "entries_read": len(rows),
        "missionctl_first_page_positions": [row["position"] for row in first_page["entries"]],
    }


def scripted_f1():
    if not __debug__:
        raise RuntimeError("the F1 proof requires executable acceptance assertions")
    seed = FIXTURES / "seed_f1"
    (model_path,) = (seed / "model").glob("*.yaml")
    model_source = model_path.read_bytes()
    model = yaml.safe_load(model_source)
    assert model["body"]["kind"] == "scripted"
    with configured(seed):
        walk = f1_walk()
        assert walk.checked["lock"]["count"] == 10
        seal = launch(walk)
        view = wait_for_end(walk, seal)
        run = seal["run_id"]
        units = walk.reply(walk.request("run_units", {"run_id": run}))["units"]
        statuses = {unit["address"]: unit["status"] for unit in units}
        assert statuses == {
            **dict.fromkeys(OUTPUTS, "accepted"),
            "scan_quick": "skipped",
            "triage": "skipped",
        }
        return {
            "commit": run_git("rev-parse", "HEAD", cwd=ROOT),
            "at": datetime.now(UTC).isoformat(),
            "run_id": run,
            "manifest_sha256": hash_bytes(walk.manifest),
            "lock": walk.checked["lock"],
            "provider_table_version": walk.checked["read_at"]["provider_table_version"],
            "configuration_hash": seal["configuration_hash"],
            "plan_hash": seal["plan_hash"],
            "model_kind": model["body"]["kind"],
            "model_body_hash": hash_canonical(model["body"]),
            "model_seed_sha256": hash_bytes(model_source),
            "package_versions": {
                name: version(name) for name in tomllib.loads((ROOT / PINS).read_text())["pins"]
            },
            "provider_cost_usd": 0,
            "result": view["result"],
            "accepted": view["accepted"],
            "units": statuses,
            **read_record(walk, run, model),
        }


if __name__ == "__main__":
    print(json.dumps(scripted_f1()))
