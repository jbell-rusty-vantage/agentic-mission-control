"""06 §18.5. Each case names the source files, its local replacements, and the expected result."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest

from mission_control.domain.agents.lifecycle_events import LIFECYCLE_EVENTS, cell_key
from mission_control.domain.search import provider_table
from mission_control.domain.search.provider_table import ProviderTableError, load_provider_table

CASES = Path(__file__).parent / "cases"
DATA = Path(provider_table.__file__).parent / "table_data"
CASES_IN_ORDER = sorted((*CASES.glob("load/*.json"), *CASES.glob("version/*.json")))


def _files(case: dict) -> dict[str, bytes]:
    files = {
        p.relative_to(DATA).as_posix(): p.read_bytes()
        for p in DATA.rglob("*")
        if p.suffix in {".yaml", ".json"} and p.is_file()
    }
    for edit in case.get("edits", []):
        name = edit["file"]
        if "replace" in edit:
            old, new = edit["replace"]
            data = files[name].decode().replace("\r\n", "\n")
            assert data.count(old) == 1, (name, old)
            files[name] = data.replace(old, new).encode()
        else:
            files[name] = json.dumps(edit["json"]).encode()
    if event_cell := case.get("event_cells"):
        capabilities = json.loads(files["capabilities.yaml"])
        provider = json.loads(files["providers/deep_agents.yaml"])
        for event in LIFECYCLE_EVENTS:
            key = cell_key(event)
            capabilities["capabilities"].append(
                {
                    "key": key,
                    "group": "rules_and_hooks",
                    "class": "guarantee",
                    "routes": ["enforce", "observe"],
                }
            )
            provider["cells"][key] = event_cell
        files["capabilities.yaml"] = json.dumps(capabilities).encode()
        files["providers/deep_agents.yaml"] = json.dumps(provider).encode()
    return files


@pytest.mark.parametrize("path", CASES_IN_ORDER, ids=lambda p: f"{p.parent.name}/{p.stem}")
def test_provider_table(path: Path) -> None:
    case = json.loads(path.read_bytes())
    base = json.loads((CASES / case["base_case"]).read_bytes()) if "base_case" in case else {}
    files = _files({**base, **case, "edits": [*base.get("edits", []), *case.get("edits", [])]})
    if "error" in case:
        with pytest.raises(ProviderTableError) as caught:
            load_provider_table(files)
        error = caught.value
        assert [error.code, error.file, error.key, error.reason] == case["error"]
        return
    table = load_provider_table(files)
    if "same_version" in case:
        original = load_provider_table(_files(base))
        assert (original.version == table.version) == case["same_version"]
        if "expected_version" in case:
            assert original.version == table.version == case["expected_version"]
            for loaded in (original, table):
                row = loaded.row(case["provider"])
                assert row is not None
                cell = row.cells[case["cell"]]
                assert cell.proof_state == "qualified" and cell.run == case["evidence"]
        return
    expected = case["expected"]
    assert list(table.providers()) == expected["providers"]
    row = table.row("provider:deep_agents")
    assert row is not None
    assert row.pin == expected["pin"] and row.runnable and row.session_class == "in_process"
    assert len(table.capabilities()) == expected["capabilities"]
    assert Counter(c.proof_state for c in row.cells.values()) == expected["proof_states"]
    assert table.qualified(row.provider) is expected["qualified"]
    assert table.version == expected["version"]
    assert table.row("provider:missing") is None
