"""Defect: `missionctl` cannot say what it can do, or cannot carry a workflow's inputs (01's build
questions, entry 48).

`missionctl --help` (and a bare `missionctl`) lists every operation of the snapshot on the CLI, as
the skill's entries name it, and exits 0 with no server; `missionctl <operation> --help` lists that
operation's flags with their forms; and `submit --inputs '<JSON>'` reaches the request as an object.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from mission_control.domain.surface.surface_generator import cli_commands, skill_entries
from mission_control.interfaces.cli.missionctl import load_snapshot, main, read_flags


def test_openai_uses_the_separate_provider_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    """The operator's SDK request never enters registry lookup or the retrying API caller."""
    from mission_control.interfaces.cli import missionctl

    def direct(words: list[str]) -> int:
        assert words == ["run", "-", "--send"]
        return 3

    monkeypatch.setattr(missionctl, "run_openai", direct)
    assert main(["openai", "run", "-", "--send"]) == 3


@pytest.mark.parametrize("argv", [[], ["--help"], ["-h"], ["help"]])
def test_the_help_lists_every_operation_of_the_snapshot(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(argv) == 0
    printed = capsys.readouterr().out
    for entry in skill_entries(load_snapshot()):
        assert entry.command_line in printed and entry.summary in printed


def test_an_operations_help_lists_its_flags(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["launch", "submit", "--help"]) == 0
    printed = capsys.readouterr().out
    assert "--inputs <inputs as JSON>   (optional)" in printed
    assert "--workflow-id <workflow_id>   (required)" in printed
    assert "MANIFEST" in printed


def test_submit_carries_the_inputs_object(tmp_path: Path) -> None:
    snapshot = load_snapshot()
    submit = {command.name: command for command in cli_commands(snapshot)}["launch_submit"]
    manifest = tmp_path / "f0.yaml"
    manifest.write_bytes(b"manifest_version: 1\n")
    fields, document = read_flags(
        submit,
        snapshot,
        ["--workflow-id", "w", "--lock-hash", "l", "--inputs", '{"topic": "agent SDKs"}',
         str(manifest)],
    )  # fmt: skip
    assert fields["inputs"] == {"topic": "agent SDKs"}
    assert document == b"manifest_version: 1\n"


def test_all_command_help_renders_including_secret_file_input(
    capsys: pytest.CaptureFixture[str],
) -> None:
    for command in cli_commands(load_snapshot()):
        assert main([*command.words, "--help"]) == 0
        text = capsys.readouterr().out
        assert text.startswith(f"missionctl {' '.join(command.words)}:")
        for flag in command.flags:
            assert flag.flag in text
        if command.name == "access_secret_put":
            assert "--value-file <path>" in text
            assert "omit the flag or use - for stdin" in text
