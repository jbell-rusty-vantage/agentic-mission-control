"""SD-173 at the authoring adapter and PostgreSQL COPY boundaries."""

import subprocess
import sys
from pathlib import Path

ENFORCER = Path(__file__).resolve().parents[2] / "tools/quality/execution_state.py"


def run_rule(root: Path) -> tuple[int, list[str]]:
    result = subprocess.run(
        [sys.executable, str(ENFORCER), "--root", str(root)],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode, result.stdout.splitlines()


def test_adapter_cannot_persist_the_result_alongside_a_temporary_blob(tmp_path: Path) -> None:
    name = "src/mission_control/adapters/storage/draft_results.py"
    path = tmp_path / name
    path.parent.mkdir(parents=True)
    path.write_text(
        "from pathlib import Path\n"
        "from tempfile import NamedTemporaryFile\n"
        "with NamedTemporaryFile(delete_on_close=False) as spool:\n"
        "    spool.write(b'blob')\n"
        "Path('check-result.json').write_bytes(b'{}')\n",
        encoding="utf-8",
    )
    assert run_rule(tmp_path) == (
        1,
        [f"execution_state.files: {name}:5: runtime writes to a durable file"],
    )


def test_copy_from_writes_state_while_copy_to_reads_it(tmp_path: Path) -> None:
    name = "packages/mission-control-db-contract/functions/record_check.sql"
    path = tmp_path / name
    path.parent.mkdir(parents=True)
    path.write_text(
        "COPY ai_engineer.check_result TO STDOUT;\n"
        "COPY mission_control.check_result FROM STDIN;\n"
        "COPY ai_engineer.check_result (id, outcome) FROM STDIN;\n",
        encoding="utf-8",
    )
    assert run_rule(tmp_path) == (
        1,
        [
            f"execution_state.schema: {name}:3: write to ai_engineer.check_result "
            "outside the mission_control schema"
        ],
    )
