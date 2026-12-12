"""The text `missionctl` prints for a result: the operation's rendered reply, as MCP sends it (U17).

A refusal is `refused_text`. A reply is rendered by the operation's own renderer: a local reply is
already typed; a server's reply arrives as JSON, so it is rebuilt with `reply_from_json` (the
converter the edge uses for requests) first. The texts of the CLI and of MCP then differ only in
the `next` lines, which the CLI shows as `missionctl` commands.

The renderer, the reply type and the title come from the operation's own domain module
`mission_control.application.<domain>.<domain>_surface`, imported by the published name's prefix,
once and only when text is printed. `missionctl` never imports `DOMAINS`, `materialize`, a handlers
module or a service (SPEC §5): each would load the whole server into every command.

Used by: interfaces/cli/missionctl.py `main`.
Calls: domain/surface/rendered_reply.py, application/edge/request_parse.py `reply_from_json`.
Spec: plan SPEC §5, §10; PROPOSAL decision 6.
"""

from __future__ import annotations

import importlib
import json
from collections.abc import Mapping

from mission_control.application.edge.request_parse import ReplyUnreadable, reply_from_json
from mission_control.domain.surface.edge_types import DispatchResult
from mission_control.domain.surface.operation_spec import OperationSpec
from mission_control.domain.surface.rendered_reply import refused_text, result_text
from mission_control.domain.surface.surface_generator import CommandSpec


def spec_of(name: str) -> OperationSpec | None:
    """The spec published as `name`, from its own domain's surface module, or None.

    Args:
        name: A published operation name; its prefix is its domain (U16).

    Returns:
        The spec, or None when no surface module of that domain declares it.
    """
    domain = name.split("_", 1)[0]
    if not domain.isidentifier():
        return None
    try:
        module = importlib.import_module(f"mission_control.application.{domain}.{domain}_surface")
    except ImportError:
        return None
    specs: tuple[OperationSpec, ...] = getattr(module, "SPECS", ())
    return next((spec for spec in specs if spec.name == name), None)


def unrendered_text(name: str, result: DispatchResult) -> str:
    """The text for a reply this `missionctl` cannot rebuild: a server of another release.

    The call is not failed for it: the headline says so, the reply's JSON follows, indented.
    """
    shown = json.dumps(result.reply, indent=2, ensure_ascii=False)
    return "\n".join(
        [
            f"This missionctl cannot render the reply of {name}; --json prints it whole.",
            *(f"  {line}" for line in shown.splitlines()),
            f"request id: {result.request_id}",
        ]
    )


def printed_text(result: DispatchResult, name: str, commands: Mapping[str, CommandSpec]) -> str:
    """The text `missionctl` prints for one result, when `--json` is not given.

    Args:
        result: The call's result; its reply is typed for a local operation and JSON for a
            server's.
        name: The published name the command resolved to, or the words as given when they name
            no command.
        commands: The commands of the snapshot `missionctl` reads, by name: they decide whether
            `name` is published and how the `next` lines are shown.

    Returns:
        The text, with no trailing newline. The exit status does not depend on it.
    """
    spec = spec_of(name) if name in commands else None
    title = spec.title if spec is not None else name
    if result.refusals:
        return refused_text(title, result.refusals, result.request_id)
    if spec is None or spec.render is None:
        return unrendered_text(name, result)
    reply = result.reply
    if not isinstance(reply, spec.reply):
        try:
            reply = reply_from_json(spec.reply, reply)
        except ReplyUnreadable:
            return unrendered_text(name, result)
    typed = DispatchResult(result.request_id, reply, ())
    return result_text(typed, title, spec.render, "cli", commands)
