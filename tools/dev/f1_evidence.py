"""Check the recorded Step 2 scripted workflow against the candidate and its provider pins."""

from __future__ import annotations

import hashlib
import re
import tomllib
from datetime import datetime
from pathlib import Path
from uuid import UUID

FIXTURE = Path("tests/tables/compiler/fixtures")
PINS = Path("src/mission_control/adapters/providers/deep_agents/pins.toml")
OUTPUTS = {
    "plan": {"brief"},
    "scan_deep": {"sdks"},
    "merge": {"report", "stats"},
    "audit": {"findings"},
}


def digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def validate(report: dict, root: Path, head: str) -> None:
    require(report["commit"] == head, "F1 commit differs from gate candidate")
    UUID(report["run_id"])
    require(datetime.fromisoformat(report["at"]).tzinfo is not None, "F1 report needs a timestamp")
    require(
        report["accepted"] is True
        and report["result"] == "completed"
        and report["model_kind"] == "scripted"
        and report["provider_cost_usd"] == 0,
        "F1 must be an accepted, completed scripted run at zero vendor cost",
    )
    for field, path in (
        ("manifest_sha256", FIXTURE / "manifests/f1.yaml"),
        ("model_seed_sha256", FIXTURE / "seed_f1/model/default@1.yaml"),
    ):
        require(report[field] == digest((root / path).read_bytes()), f"F1 {field} differs from H")
    require(report["lock"]["count"] == 10, "F1 requires its ten-entry lock")
    hashes = [
        report["lock"]["hash"],
        report["model_body_hash"],
        report["configuration_hash"],
        report["plan_hash"],
        report["provider_table_version"],
    ]
    pins = tomllib.loads((root / PINS).read_text(encoding="utf-8"))["pins"]
    require(report["package_versions"] == pins, "F1 package versions differ from candidate pins")
    require(
        report["units"]
        == {**dict.fromkeys(OUTPUTS, "accepted"), "scan_quick": "skipped", "triage": "skipped"},
        "F1 unit results differ from the scripted path",
    )
    require(
        set(report["outputs"]) == set(report["sessions"]) == set(OUTPUTS),
        "F1 requires session and output readback for all four accepted units",
    )
    addresses = set()
    for stage, names in OUTPUTS.items():
        session = report["sessions"][stage]
        require(
            session["provider"] == "provider:deep_agents"
            and session["pin"] == pins["deepagents"]
            and session["package_pins"] == pins,
            f"{stage}: provider or package pins differ",
        )
        require(
            session["model"] == "model:default@1"
            and session["model_body_hash"] == report["model_body_hash"],
            f"{stage}: scripted model differs from the fixture",
        )
        hashes.extend(
            session[key]
            for key in ("configuration_hash", "instruction_hash", "tools_hash", "composition_hash")
        )
        outputs = report["outputs"][stage]
        require(set(outputs) == names, f"{stage}: missing or unexpected F1 output")
        for name, row in outputs.items():
            require(
                re.fullmatch(rf"{stage}/attempt:1/session:1/entry:[1-9][0-9]*", row["address"])
                is not None
                and row["address"] not in addresses,
                f"{stage}/{name}: invalid output address",
            )
            addresses.add(row["address"])
            require(
                row["state"] == "present"
                and type(row["size"]) is int
                and row["size"] > 0
                and row["size"] == row["opened_size"]
                and row["hash"] == row["opened_hash"],
                f"{stage}/{name}: readback disagrees with the recorded output",
            )
            hashes.append(row["hash"])
    require(
        all(re.fullmatch(r"sha256:[0-9a-f]{64}", value) for value in hashes),
        "F1 contains an invalid digest",
    )
    positions = report["missionctl_first_page_positions"]
    require(
        isinstance(positions, list)
        and bool(positions)
        and all(type(p) is int and p > 0 for p in positions)
        and sorted(set(positions)) == positions
        and len(positions) <= report["entries_read"]
        and report["entries_read"] >= len(addresses) + len(OUTPUTS),
        "F1 requires a nonempty ordered missionctl page and complete HTTP readback",
    )
