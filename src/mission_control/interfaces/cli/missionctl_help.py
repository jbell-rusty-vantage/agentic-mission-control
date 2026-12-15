"""The help of `missionctl` (01's build questions, entry 48): `missionctl`, `missionctl --help`
(or `-h`, `help`), `missionctl <domain> --help` and `missionctl <domain> <verb...> --help`.

Composed from the registry's snapshot alone, as every other fact of the surface is (SD-89): the
commands are `skill_entries`', each with its command line and summary, grouped by domain under the
domain's title (each entry's owner), and a command's flags are its `CommandSpec`'s, with their
forms. Pure: `missionctl.main` loads the snapshot, prints the text and exits 0, reaching no server.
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
    "secret": "<path> (omit the flag or use - for stdin, never pass the secret itself)",
}


def asks_for_help(words: Sequence[str]) -> bool:
    """No words at all, or a help word among them."""
    return not words or bool(HELP_WORDS.intersection(words))


def find_command(
    commands: Sequence[CommandSpec], words: Sequence[str]
) -> tuple[CommandSpec | None, tuple[str, ...]]:
    """The command named by the longest run of leading words, and the words after it (a
    document path). `run output body` is `run_output_body`; `run output` is `run_output`.

    Returns:
        The command, or None when no leading words name one, and the words left over.
    """
    by_words = {command.words: command for command in commands}
    for length in range(len(words), 0, -1):
        command = by_words.get(tuple(words[:length]))
        if command is not None:
            return command, tuple(words[length:])
    return None, tuple(words)


def render_help(snapshot: RegistrySnapshot, words: Sequence[str]) -> str:
    """One command's help when the words name a command, one domain's list when they name a
    domain, else the list of every command."""
    commands = cli_commands(snapshot)
    command, _ = find_command(commands, words)
    if command is not None:
        return command_help(command, snapshot)
    domains = {command.words[0] for command in commands}
    domain = words[0] if words and words[0] in domains else None
    return help_text(snapshot, domain)


def help_text(snapshot: RegistrySnapshot, domain: str | None = None) -> str:
    """Every command of this release, or of one domain, by domain as `skill_entries` names it."""
    lines = [
        f"missionctl, the command line of Mission Control (release {snapshot.release})",
        "",
        "usage: missionctl <domain> <verb...> [--<field> VALUE]... [MANIFEST] [--json]"
        " [--profile P] [--server URL] [--request-id ID]",
        "       missionctl <domain> --help            for one domain's commands",
        "       missionctl <domain> <verb...> --help  for one command's flags",
        "       missionctl openai --help             local direct SDK, separate credentials",
    ]
    shown = None
    for entry in skill_entries(snapshot):
        entry_domain = entry.name.split("_", 1)[0]
        if domain is not None and entry_domain != domain:
            continue
        if entry_domain != shown:
            shown = entry_domain
            lines += ["", snapshot.entries[entry.name].owner]
        marks = _marks(snapshot, entry.name)
        lines += [f"  {entry.command_line}", f"      {entry.summary}{marks}"]
    lines += [
        "",
        "A reply prints as a headline, its facts and `next:` (the exact next commands);",
        "--json prints the envelope instead.",
        "Every operation takes --json (the envelope as JSON), --profile <installation> (a",
        "profile of <home>/.missionctl), --server <address> and --request-id <id>. A field",
        "whose value is an object is given as JSON. Exit: 0 a reply; 1 a refusal to mend;",
        "3 one a person must act on; 4 a passing outage; 5 an internal error.",
    ]
    return "\n".join(lines)


def _marks(snapshot: RegistrySnapshot, name: str) -> str:
    """` [person]` for a person-only command and ` [offline]` for one that needs no server."""
    facts = snapshot.entries[name]
    return (" [person]" if facts.person_only else "") + (" [offline]" if facts.local else "")


def command_help(command: CommandSpec, snapshot: RegistrySnapshot) -> str:
    """One command's flags, from the snapshot: each field, required or not, and its form."""
    facts = snapshot.entries[command.name]
    lines = [f"missionctl {' '.join(command.words)}: {facts.summary}", ""]
    if command.document_field is not None:
        lines.append(f"  {command.document_field.upper()}   the document's path, or - for stdin")
    for flag in command.flags:
        hint = FORM_HINTS[flag.form].format(field=flag.field)
        need = "required" if flag.required else "optional"
        lines.append(f"  {flag.flag} {hint}".rstrip() + f"   ({need})")
    lines += ["", "Also: --json, --profile <installation>, --server <address>, --request-id <id>."]
    return "\n".join(lines)
