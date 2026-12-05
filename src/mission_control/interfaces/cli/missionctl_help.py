"""The help of `missionctl` (01's build questions, entry 48): `missionctl`, `missionctl --help`
(or `-h`, `help`) and `missionctl <operation> --help`.

Composed from the registry's snapshot alone, as every other fact of the surface is (SD-89): the list
of operations is `skill_entries`', each with its command line and summary, and an operation's flags
are its `CommandSpec`'s, with their forms. Pure: `missionctl.main` loads the snapshot, prints the
text and exits 0, reaching no server.
"""

from __future__ import annotations

from collections.abc import Sequence

from mission_control.domain.surface.edge_types import RegistrySnapshot
from mission_control.domain.surface.surface_generator import (
    CommandSpec,
    cli_commands,
    skill_entries,
)

HELP_WORDS = frozenset({"-h", "--help", "help"})
FORM_HINTS = {
    "value": "<{field}>",
    "json": "<{field} as JSON>",
    "repeat": "<{field}> (repeat for each item)",
    "switch": "",
}


def asks_for_help(words: Sequence[str]) -> bool:
    """No words at all, or a help word among them."""
    return not words or bool(HELP_WORDS.intersection(words))


def render_help(snapshot: RegistrySnapshot, name: str | None) -> str:
    """The named operation's help when the CLI has it, else the list of every operation."""
    command = {c.name: c for c in cli_commands(snapshot)}.get(name or "")
    return help_text(snapshot) if command is None else command_help(command, snapshot)


def help_text(snapshot: RegistrySnapshot) -> str:
    """Every command of this release, as `skill_entries` names it."""
    lines = [
        f"missionctl, the command line of Mission Control (release {snapshot.release})",
        "",
        "usage: missionctl <operation> [--<field> VALUE]... [MANIFEST] [--json] [--profile P]"
        " [--server URL] [--request-id ID]",
        "       missionctl <operation> --help   for one operation's flags",
        "",
        "operations (their required flags):",
    ]
    for entry in skill_entries(snapshot):
        lines += [f"  {entry.command_line}", f"      {entry.summary}"]
    lines += [
        "",
        "Every operation takes --json (the envelope as JSON), --profile <installation> (a",
        "profile of <home>/.missionctl), --server <address> and --request-id <id>. A field",
        "whose value is an object is given as JSON. Exit: 0 a reply; 1 a refusal to mend;",
        "3 one a person must act on; 4 a passing outage; 5 an internal error.",
    ]
    return "\n".join(lines)


def command_help(command: CommandSpec, snapshot: RegistrySnapshot) -> str:
    """One operation's flags, from the snapshot: each field, required or not, and its form."""
    facts = snapshot.entries[command.name]
    lines = [f"missionctl {command.name}: {facts.summary}", ""]
    if command.document_field is not None:
        lines.append(f"  {command.document_field.upper()}   the document's path, or - for stdin")
    for flag in command.flags:
        hint = FORM_HINTS[flag.form].format(field=flag.field)
        need = "required" if flag.required else "optional"
        lines.append(f"  {flag.flag} {hint}".rstrip() + f"   ({need})")
    lines += ["", "Also: --json, --profile <installation>, --server <address>, --request-id <id>."]
    return "\n".join(lines)
