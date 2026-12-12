"""`missionctl`, the command line of Mission Control (01, 7.4, the binders; 5.8; 9.3 and 9.4).

A client program, not one of the four processes. Its commands are `cli_commands` of the snapshot it
was built at: at the release `dev`, `.generated/registry.json` of the working tree (which `./dev
docs` writes); in a cut release, its shipped `mission_control/shipped/registry.json` (A2). In order
(9.3):

1. The request id: `--request-id`, or one minted before anything else; every try carries it.
2. The command's name; an unknown one is `OPERATION_UNKNOWN`, with `missionctl` as its `what`.
3. Its flags: an unknown one is `REQUEST_INVALID`, `unknown_field`; a missing required one
   `missing_field`; a document path that cannot be read `document_unreadable`.
4. An operation of `LOCAL_OPERATIONS` runs here, by `dispatch_local`, with no server and no
   credential (R-01-49). Any other reads one `missionctl` profile (5.8) and is sent to the API as
   the API binder takes it, through `repeat_passing` (A6): a server that does not answer is
   `SERVICE_UNAVAILABLE`, reason `mission_control`, tried three times in all. The profile is
   `adapters/local/missionctl_profile.py`'s; the request is sent by `missionctl_client.py`.
5. It prints the envelope, rendered for a person, or as JSON with `--json`, and exits with
   `to_wire`'s exit, 0 for a reply.

Every command takes `--json`, `--profile <installation>`, `--server <address>` and
`--request-id <id>`. Its own failures are refusals with the edge's codes, built here. Before all
of this, a bare call or `--help` prints the help of `missionctl_help.py` and exits 0.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import math
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path

from mission_control.adapters.local.missionctl_profile import WHAT, ProfileRefused, read_profile
from mission_control.application.edge.edge_codes import edge_refusal, request_invalid
from mission_control.application.edge.local_dispatch import dispatch_local
from mission_control.application.edge.request_parse import accept_request_id
from mission_control.domain.surface.edge_catalog import EDGE_WIRE
from mission_control.domain.surface.edge_types import (
    DispatchResult,
    JsonValue,
    Refused,
    RegistrySnapshot,
)
from mission_control.domain.surface.local_operations import LOCAL_OPERATIONS
from mission_control.domain.surface.snapshot_file import snapshot_from_json
from mission_control.domain.surface.surface_generator import (
    CommandSpec,
    FlagSpec,
    cli_commands,
    envelope,
    to_wire,
)
from mission_control.interfaces.cli import missionctl_help as cli_help
from mission_control.interfaces.cli.missionctl_client import call_server
from mission_control.interfaces.cli.missionctl_files import list_items, read_file
from mission_control.release import RELEASE

GLOBAL_VALUES = ("--profile", "--server", "--request-id")


# ------------------------------------------------------------------------------- the snapshot


def snapshot_path() -> Path:
    """`.generated/registry.json` of the working tree this package is in (release `dev`)."""
    return Path(__file__).resolve().parents[4] / ".generated" / "registry.json"


def load_snapshot(source: Path | Traversable | None = None) -> RegistrySnapshot:
    """The snapshot `missionctl` was built at (A2): `.generated/registry.json` at the release `dev`,
    its shipped file in a cut release, or `source` when given. One it cannot read is refused
    `document_unreadable`, with the remedy "Run `./dev docs`." (7.6)."""
    if source is None:
        shipped = resources.files("mission_control") / "shipped" / "registry.json"
        source = snapshot_path() if RELEASE == "dev" else shipped
    try:
        return snapshot_from_json(json.loads(source.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        refusal = request_invalid(
            WHAT, "document_unreadable", remedy_key="run_dev_docs", path=str(source)
        )
        raise Refused(refusal) from None


# ---------------------------------------------------------------------------- the arguments


@dataclass
class Arguments:
    words: tuple[str, ...] = ()  # the leading words: a command's words, then maybe a document
    json: bool = False
    profile: str | None = None
    server: str | None = None
    request_id: str | None = None
    rest: tuple[str, ...] = ()


def split_flag(token: str) -> tuple[str, str | None]:
    flag, equals, value = token.partition("=")
    return flag, (value if equals else None)


def read_globals(argv: Sequence[str]) -> Arguments:
    """The flags every command takes, wherever they stand, and the words before the command's first
    flag, which name it (`find_command`). What remains is the command's own."""
    found = Arguments()
    words: list[str] = []
    rest: list[str] = []
    tokens = list(argv)
    index = 0
    while index < len(tokens):
        token = tokens[index]
        flag, value = split_flag(token)
        if flag == "--json" and value is None:
            found.json = True
        elif flag in GLOBAL_VALUES:
            if value is None and index + 1 < len(tokens):
                index += 1
                value = tokens[index]
            setattr(found, flag[2:].replace("-", "_"), value or "")
        elif not rest and not token.startswith("-"):
            words.append(token)
        else:
            rest.append(token)
        index += 1
    found.words, found.rest = tuple(words), tuple(rest)
    return found


def convert(value: str, schema: JsonValue) -> JsonValue:
    """A flag's text as its field's schema asks: an integer or a number when it reads as one, and
    otherwise the text as given, which the edge's `parse` refuses with its own words when the field
    takes no text (A5, `parse` step 4)."""
    if not isinstance(schema, dict):
        return value
    # Nullable fields and integer Literal choices have no top-level "type" in the registry.
    variants = schema.get("anyOf")
    if isinstance(variants, list):
        concrete = [v for v in variants if isinstance(v, dict) and v.get("type") != "null"]
        if len(concrete) == 1:
            return convert(value, concrete[0])
    kind = schema.get("type")
    choices = schema.get("enum")
    if isinstance(choices, list) and choices and all(type(item) is int for item in choices):
        kind = "integer"
    with contextlib.suppress(ValueError):
        if kind == "integer":
            return int(value)
        if kind == "number" and math.isfinite(number := float(value)):
            return number  # `nan` and `inf` are no JSON number: they pass as text, refused
    return value


def read_flags(
    command: CommandSpec, snapshot: RegistrySnapshot, tokens: Sequence[str]
) -> tuple[dict[str, JsonValue], bytes | None]:
    """The command's flags as the request's fields, and the document's bytes (A3)."""
    name = command.name
    flags: Mapping[str, FlagSpec] = {spec.flag: spec for spec in command.flags}
    raw = snapshot.entries[name].request_schema.get("properties")
    schemas = raw if isinstance(raw, dict) else {}
    fields: dict[str, JsonValue] = {}
    repeated: dict[str, list[JsonValue]] = {}
    positional: list[str] = []
    index = 0
    while index < len(tokens):
        word = tokens[index]
        index += 1
        if not word.startswith("--"):
            positional.append(word)
            continue
        flag, value = split_flag(word)
        spec = flags.get(flag)
        if spec is None:
            raise Refused(request_invalid(name, "unknown_field", field=flag))
        if spec.form == "switch":
            fields[spec.field] = True
            continue
        if value is None:
            if index >= len(tokens):
                raise Refused(request_invalid(name, "missing_field", field=flag))
            value = tokens[index]
            index += 1
        if spec.form == "secret":
            fields[spec.field] = read_file(value, name, secret=True)
            continue
        if spec.form == "json":
            try:
                fields[spec.field] = json.loads(value)
            except ValueError:
                raise Refused(
                    request_invalid(name, "wrong_type", field=flag, expected="a JSON value")
                ) from None
        elif spec.form == "repeat":
            given = list_items(value, schemas.get(spec.field, {}), convert)
            repeated.setdefault(spec.field, []).extend(given)
        else:
            fields[spec.field] = convert(value, schemas.get(spec.field))
    fields.update(repeated)
    for spec in command.flags:
        if spec.form == "secret" and spec.field not in fields:
            fields[spec.field] = read_file("-", name, secret=True)
    for spec in command.flags:
        if spec.required and spec.field not in fields:
            raise Refused(request_invalid(name, "missing_field", field=spec.flag))
    document = None
    if command.document_field is not None:
        if not positional:
            raise Refused(request_invalid(name, "missing_field", field=command.document_field))
        document = read_file(positional.pop(0), name)
    if positional:
        raise Refused(request_invalid(name, "unknown_field", field=positional[0]))
    return fields, document


# --------------------------------------------------------------------------------- the output


def render(document: Mapping[str, JsonValue]) -> str:
    """The envelope for a person: each field of the reply, or each refusal with its remedy."""
    lines = [f"request id: {document['request_id']}"]
    reply = document.get("reply")
    if isinstance(reply, dict):
        lines += [f"{key}: {json.dumps(value)}" for key, value in reply.items()]
    refusals = document.get("refusals")
    for item in refusals if isinstance(refusals, list) else []:
        if not isinstance(item, dict):
            continue
        remedy = item["remedy"]
        reason = f" ({item['reason']})" if item.get("reason") else ""
        lines.append(f"{item['code']}{reason}: {item['what']}")
        lines.append(f"  {item['why']}")
        if isinstance(remedy, dict):
            lines.append(f"  {remedy['text']}")
    return "\n".join(lines)


def exit_of(result: DispatchResult, snapshot: RegistrySnapshot | None) -> int:
    if not result.refusals:
        return 0
    if snapshot is not None:
        return to_wire(result.refusals, snapshot).exit
    return EDGE_WIRE[result.refusals[0].code][1]


def run(argv: Sequence[str]) -> tuple[DispatchResult, RegistrySnapshot | None, bool]:
    found = read_globals(argv)
    request_id, refused_id = accept_request_id(found.request_id, WHAT)
    snapshot: RegistrySnapshot | None = None
    try:
        if refused_id is not None:
            raise Refused(refused_id)
        snapshot = load_snapshot()
        command, leftover = cli_help.find_command(cli_commands(snapshot), found.words)
        if command is None:
            raise Refused(edge_refusal("OPERATION_UNKNOWN", WHAT, reason="no_such_name"))
        fields, document = read_flags(command, snapshot, (*leftover, *found.rest))
        local = LOCAL_OPERATIONS.get(command.name)
        if local is not None:
            result = dispatch_local(local, fields, document, request_id, codes=snapshot.codes)
            return result, snapshot, found.json
        profile = read_profile(found.profile)
        server = found.server or profile.server
        result = asyncio.run(
            call_server(snapshot, command.name, profile, server, fields, document, request_id)
        )
    except Refused as refused:
        result = DispatchResult(request_id, None, refused.refusals)
    except ProfileRefused as refused:
        result = DispatchResult(request_id, None, (refused.refusal,))
    return result, snapshot, found.json


def main(argv: Sequence[str] | None = None) -> int:
    # UTF-8 whatever the console's code page, so a captured reply always decodes (2026-12-10).
    with contextlib.suppress(AttributeError, ValueError):
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    words = sys.argv[1:] if argv is None else argv
    if cli_help.asks_for_help(words):
        with contextlib.suppress(Refused):  # an unreadable snapshot is refused as any call is
            asked = read_globals([w for w in words if w not in cli_help.HELP_WORDS]).words
            sys.stdout.write(cli_help.render_help(load_snapshot(), asked) + "\n")
            return 0
    result, snapshot, as_json = run(words)
    document = envelope(result)
    text = json.dumps(document, ensure_ascii=False) if as_json else render(document)
    sys.stdout.write(text + "\n")
    return exit_of(result, snapshot)


if __name__ == "__main__":
    sys.exit(main())
