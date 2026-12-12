"""The text a person or an agent reads for one result, the same on the CLI and over MCP.

    <headline: what happened>
      <the few facts a reader acts on>
    next:
      <the exact next calls>
    request id: <id>

A refusal reads:

    Refused: <what was being done>
      CODE (reason) at <where>: what
        why: ...
        fix: ...
    request id: <id>

A renderer writes each `next` line once, as `<operation> field=value ...`; `next_line_for` shows it
in each surface's syntax. The two texts of one result can differ only there.

Used by: interfaces/mcp/mcp_binder.py, interfaces/cli/missionctl_text.py.
Calls: nothing outside domain/surface.
Spec: plan SPEC §10; PROPOSAL decision 6; design/SHARED-CONVENTIONS.md §5.
"""

import re
import shlex
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Literal

from mission_control.domain.surface.edge_types import DispatchResult, Refusal
from mission_control.domain.surface.operation_spec import Rendered
from mission_control.domain.surface.surface_generator import CommandSpec

# Where a rendered text is shown; both are members of `edge_types.Surface`.
TextSurface = Literal["cli", "mcp"]

INDENT = "  "
# One word of a `next` line: a run of non-space characters, in which a `<placeholder>` or a
# "quoted value" may hold spaces (`address=<one address above>`, `query="<words>"`).
_WORD = re.compile(r'(?:<[^>]*>|"[^"]*"|[^\s<"])+')
_FIELD_VALUE = re.compile(r"([a-z][a-z0-9_]*)=(.*)", re.DOTALL)


def _is_placeholder(value: str) -> bool:
    """True for a value the reader fills in, such as `<one ref above>`."""
    return value.startswith("<") and value.endswith(">")


def _cli_word(word: str, command: CommandSpec) -> str:
    """One `field=value` word as the command's flag and value; any other word unchanged.

    The flag is the command's own for that field (`--manifest` is the positional document, a
    secret's flag ends in `-file`); a value is quoted with `shlex` when it needs it, and a
    placeholder is shown as written.
    """
    matched = _FIELD_VALUE.fullmatch(word)
    if matched is None:
        return word
    field, value = matched.groups()
    if len(value) >= 2 and value.startswith('"') and value.endswith('"'):
        value = value[1:-1]
    shown = value if _is_placeholder(value) else shlex.quote(value)
    if field == command.document_field:
        return shown
    flag = next((flag for flag in command.flags if flag.field == field), None)
    if flag is None:
        return word
    if flag.form == "switch":
        return flag.flag if value == "true" else word
    return f"{flag.flag} {shown}"


def next_line_for(surface: TextSurface, line: str, commands: Mapping[str, CommandSpec]) -> str:
    """Show one `next` line in a surface's syntax.

    A line is written `<operation> field=value ...`. On the CLI it becomes
    `missionctl <words> --field value`, from that operation's command: its words and its flags.
    Over MCP, and for a line whose first word is not an operation with a command, it is returned
    unchanged.

    Args:
        surface: Where the line is shown.
        line: The line as the renderer wrote it.
        commands: The `missionctl` command of each published operation that has one, by name.

    Returns:
        The line as that surface shows it.
    """
    words = _WORD.findall(line)
    command = commands.get(words[0]) if words else None
    if surface == "mcp" or command is None:
        return line
    return " ".join(
        ["missionctl", *command.words, *(_cli_word(word, command) for word in words[1:])]
    )


def _indented(text: str, depth: int) -> list[str]:
    """Each line of a possibly multi-line text, indented `depth` steps."""
    return [INDENT * depth + part for part in text.splitlines() or [""]]


def rendered_text(
    rendered: Rendered,
    request_id: str,
    surface: TextSurface,
    commands: Mapping[str, CommandSpec],
) -> str:
    """The text of a reply: its headline, its facts, `next:` when it has next calls, the request id.

    Args:
        rendered: What the operation's renderer made of the reply.
        request_id: The call's request id.
        surface: Where the text is shown; it decides the `next` lines' syntax.
        commands: The `missionctl` commands by operation name (`next_line_for`).

    Returns:
        The text, with no trailing newline.
    """
    lines = [rendered.headline]
    for fact in rendered.lines:
        if fact:
            lines += _indented(fact, 1)
    if rendered.next:
        lines.append("next:")
        lines += [INDENT + next_line_for(surface, line, commands) for line in rendered.next]
    lines.append(f"request id: {request_id}")
    return "\n".join(lines)


def refused_text(title: str, refusals: Sequence[Refusal], request_id: str) -> str:
    """The text of a refused call, the same on every surface.

    Args:
        title: What was being done: the operation's title, or the name as given when it names
            no operation.
        refusals: The call's refusals, in order.
        request_id: The call's request id.

    Returns:
        The text, with no trailing newline.
    """
    lines = [f"Refused: {title[:1].lower()}{title[1:]}"]
    for refusal in refusals:
        reason = f" ({refusal.reason})" if refusal.reason else ""
        where = f" at {refusal.where}" if refusal.where else ""
        lines += _indented(f"{refusal.code}{reason}{where}: {refusal.what}", 1)
        lines += _indented(f"why: {refusal.why}", 2)
        lines += _indented(f"fix: {refusal.remedy.text}", 2)
    lines.append(f"request id: {request_id}")
    return "\n".join(lines)


def result_text(
    result: DispatchResult,
    title: str,
    render: Callable[[Any], Rendered],  # Any: each renderer takes its own reply type
    surface: TextSurface,
    commands: Mapping[str, CommandSpec],
) -> str:
    """The text for a result whose reply is the typed reply: refused, or rendered.

    Args:
        result: The call's result; its reply, when it has one, is of the operation's reply type.
        title: The operation's title.
        render: The operation's renderer.
        surface: Where the text is shown.
        commands: The `missionctl` commands by operation name (`next_line_for`).

    Returns:
        The text, with no trailing newline.
    """
    if result.refusals:
        return refused_text(title, result.refusals, result.request_id)
    return rendered_text(render(result.reply), result.request_id, surface, commands)
