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
   `SERVICE_UNAVAILABLE`, reason `mission_control`, tried three times in all.
5. It prints the envelope, rendered for a person, or as JSON with `--json`, and exits with
   `to_wire`'s exit, 0 for a reply.

Every command takes `--json`, `--profile <installation>`, `--server <address>` and
`--request-id <id>`. Its own failures are refusals with the edge's codes, built here.
"""

from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from importlib import resources
from pathlib import Path
from typing import Any, cast

import httpx

from mission_control.application.edge.edge_codes import EDGE_WIRE, edge_refusal, request_invalid
from mission_control.application.edge.local_dispatch import dispatch_local
from mission_control.application.edge.repeat_passing import repeat_passing
from mission_control.application.edge.request_parse import is_request_id, mint_request_id
from mission_control.domain.surface.edge_types import (
    DispatchResult,
    Edit,
    FailureKind,
    Hash,
    JsonValue,
    Refusal,
    RegistrySnapshot,
    Remedy,
)
from mission_control.domain.surface.local_operations import LOCAL_OPERATIONS
from mission_control.domain.surface.operation_registry import snapshot_from_json
from mission_control.domain.surface.surface_generator import (
    CommandSpec,
    FlagSpec,
    cli_commands,
    envelope,
    routes,
    to_wire,
)
from mission_control.release import RELEASE

WHAT = "missionctl"
GLOBAL_VALUES = ("--profile", "--server", "--request-id")
PROFILE_KEYS = frozenset({"server", "token", "kind"})
# A try's time limit: the server answers `show_status` within its probes' 2 seconds.
TRY_SECONDS = 30.0


class Refused(Exception):
    """A refusal `missionctl` builds itself: printed as the envelope, with its exit."""

    def __init__(self, refusal: Refusal) -> None:
        super().__init__(refusal.why)
        self.refusal = refusal


# ------------------------------------------------------------------------------- the snapshot


def snapshot_path() -> Path:
    """`.generated/registry.json` of the working tree this package is in (release `dev`)."""
    return Path(__file__).resolve().parents[4] / ".generated" / "registry.json"


def load_snapshot() -> RegistrySnapshot:
    try:
        if RELEASE == "dev":
            text = snapshot_path().read_text(encoding="utf-8")
        else:
            shipped = resources.files("mission_control") / "shipped" / "registry.json"
            text = shipped.read_text(encoding="utf-8")
        return snapshot_from_json(json.loads(text))
    except (OSError, ValueError):
        why = f"The file `{snapshot_path()}` could not be read."
        refusal = edge_refusal("REQUEST_INVALID", WHAT, reason="document_unreadable", why=why)
        raise Refused(replace(refusal, remedy=Remedy(text="Run `./dev docs`."))) from None


# ---------------------------------------------------------------------------- the arguments


@dataclass
class Arguments:
    name: str | None = None
    json: bool = False
    profile: str | None = None
    server: str | None = None
    request_id: str | None = None
    rest: tuple[str, ...] = ()


def split_flag(token: str) -> tuple[str, str | None]:
    flag, equals, value = token.partition("=")
    return flag, (value if equals else None)


def read_globals(argv: Sequence[str]) -> Arguments:
    """The flags every command takes, wherever they stand, and the command's name: the first
    word that is not a flag or a flag's value. What remains is the command's own."""
    found = Arguments()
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
        elif found.name is None and not token.startswith("-"):
            found.name = token
        else:
            rest.append(token)
        index += 1
    found.rest = tuple(rest)
    return found


def convert(value: str, schema: JsonValue, flag: str, name: str) -> JsonValue:
    """A flag's text as its field's schema asks: a number, an integer, or the text."""
    kind = schema.get("type") if isinstance(schema, dict) else None
    try:
        if kind == "integer":
            return int(value)
        if kind == "number":
            return float(value)
    except ValueError:
        raise Refused(
            request_invalid(name, "wrong_type", field=flag, expected=f"an {kind}")
        ) from None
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
        if spec.form == "json":
            try:
                fields[spec.field] = json.loads(value)
            except ValueError:
                raise Refused(
                    request_invalid(name, "wrong_type", field=flag, expected="a JSON value")
                ) from None
        elif spec.form == "repeat":
            items = schemas.get(spec.field, {})
            item = items.get("items") if isinstance(items, dict) else None
            held = fields.setdefault(spec.field, [])
            assert isinstance(held, list)
            held.append(convert(value, item, flag, name))
        else:
            fields[spec.field] = convert(value, schemas.get(spec.field), flag, name)
    for spec in command.flags:
        if spec.required and spec.field not in fields:
            raise Refused(request_invalid(name, "missing_field", field=spec.flag))
    document = None
    if command.document_field is not None:
        if not positional:
            raise Refused(request_invalid(name, "missing_field", field=command.document_field))
        document = read_document(positional.pop(0), name)
    if positional:
        raise Refused(request_invalid(name, "unknown_field", field=positional[0]))
    return fields, document


def read_document(path: str, name: str) -> bytes:
    try:
        return sys.stdin.buffer.read() if path == "-" else Path(path).read_bytes()
    except OSError:
        raise Refused(request_invalid(name, "document_unreadable", path=path)) from None


# ------------------------------------------------------------------------------ the profile


@dataclass(frozen=True)
class Profile:
    server: str
    token: str
    kind: str


def unclear(found: str) -> Refused:
    return Refused(request_invalid(WHAT, "profile_unclear", found=found))


def read_profile_file(path: Path) -> Profile:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise unclear(f"`{path.name}` is not JSON") from None
    if not isinstance(document, dict) or not set(document) <= PROFILE_KEYS:
        raise unclear(f"`{path.name}` holds a key other than `server`, `token` and `kind`")
    server, token, kind = document.get("server"), document.get("token"), document.get("kind")
    if not isinstance(server, str) or not isinstance(token, str) or not server or not token:
        raise unclear(f"`{path.name}` lacks `server` or `token`")
    if kind not in (None, "owner", "agent"):
        raise unclear(f"`{path.name}` has the kind `{kind}`")
    return Profile(server=server, token=token, kind=kind or "owner")


def read_profile(chosen: str | None) -> Profile:
    """5.8: `--profile` picks one; with none, the one present, or with several the one of kind
    `owner`; with none present, `UNAUTHENTICATED`."""
    folder = Path.home() / ".missionctl"
    if chosen is not None:
        path = folder / f"{chosen}.json"
        if not path.is_file():
            raise Refused(edge_refusal("UNAUTHENTICATED", WHAT))
        return read_profile_file(path)
    paths = sorted(folder.glob("*.json")) if folder.is_dir() else []
    if not paths:
        raise Refused(edge_refusal("UNAUTHENTICATED", WHAT))
    profiles = [read_profile_file(path) for path in paths]
    if len(profiles) == 1:
        return profiles[0]
    owners = [profile for profile in profiles if profile.kind == "owner"]
    if len(owners) != 1:
        names = ", ".join(f"`{path.name}`" for path in paths)
        raise unclear(f"{names}, and not one of kind `owner`")
    return owners[0]


# ------------------------------------------------------------------------------- the request


def refusal_from_json(item: Mapping[str, Any]) -> Refusal:
    """One refusal as it travels (5.5), read back."""
    remedy = item.get("remedy") or {}
    edit = remedy.get("edit")
    return Refusal(
        code=str(item["code"]),
        reason=item.get("reason"),
        where=str(item.get("where", "")),
        what=str(item["what"]),
        why=str(item["why"]),
        retry_safe=bool(item["retry_safe"]),
        remedy=Remedy(
            text=str(remedy.get("text", "")),
            edit=None if edit is None else Edit(edit["op"], edit["pointer"], edit.get("value")),
        ),
        see=str(item["see"]),
        kind=cast(FailureKind, item["kind"]),
        fingerprint=Hash(str(item["fingerprint"])),
        detail_ref=item.get("detail_ref"),
    )


async def send(
    client: httpx.AsyncClient,
    url: str,
    token: str,
    fields: Mapping[str, JsonValue],
    name: str,
    request_id: str,
) -> DispatchResult:
    """One try, as the API binder takes it; a server that does not answer is
    `SERVICE_UNAVAILABLE`, reason `mission_control`."""
    headers = {
        "Authorization": f"Bearer {token}",
        "MC-Request-Id": request_id,
        "MC-Client-Release": RELEASE,
    }
    unavailable = DispatchResult(
        request_id,
        None,
        (edge_refusal("SERVICE_UNAVAILABLE", name, reason="mission_control"),),
    )
    try:
        response = await client.post(url, json=dict(fields), headers=headers)
        body = response.json()
    except (httpx.HTTPError, ValueError):
        return unavailable
    if not isinstance(body, dict) or "request_id" not in body:
        return unavailable
    refusals = tuple(refusal_from_json(item) for item in body.get("refusals") or ())
    return DispatchResult(str(body["request_id"]), body.get("reply"), refusals)


async def call_server(
    snapshot: RegistrySnapshot,
    name: str,
    profile: Profile,
    server: str,
    fields: Mapping[str, JsonValue],
    request_id: str,
) -> DispatchResult:
    path = next(route.path for route in routes(snapshot) if route.name == name)
    url = server.rstrip("/") + path
    async with httpx.AsyncClient(timeout=TRY_SECONDS) as client:

        async def once(given: str) -> DispatchResult:
            return await send(client, url, profile.token, fields, name, given)

        return await repeat_passing(once, request_id)


# --------------------------------------------------------------------------------- the output


def render(document: Mapping[str, JsonValue]) -> str:
    """The envelope for a person: each field of the reply, or each refusal with its remedy."""
    lines = [f"request id: {document['request_id']}"]
    reply = document.get("reply")
    if isinstance(reply, dict):
        lines += [f"{key}: {json.dumps(value)}" for key, value in reply.items()]
    refusals = document.get("refusals")
    for item in refusals if isinstance(refusals, list) else []:
        assert isinstance(item, dict)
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
    given = found.request_id
    request_id = given if given is not None and is_request_id(given) else mint_request_id()
    snapshot: RegistrySnapshot | None = None
    try:
        if given is not None and not is_request_id(given):
            why = (
                "The request id is not 1 to 128 characters of letters, digits, `.`, `_`, `:`"
                " and `-`."
            )
            raise Refused(edge_refusal("REQUEST_INVALID", WHAT, reason="wrong_type", why=why))
        snapshot = load_snapshot()
        commands = {command.name: command for command in cli_commands(snapshot)}
        command = commands.get(found.name or "")
        if command is None:
            raise Refused(edge_refusal("OPERATION_UNKNOWN", WHAT, reason="no_such_name"))
        fields, document = read_flags(command, snapshot, found.rest)
        local = LOCAL_OPERATIONS.get(command.name)
        if local is not None:
            result = dispatch_local(local, fields, document, request_id)
            return result, snapshot, found.json
        profile = read_profile(found.profile)
        server = found.server or profile.server
        result = asyncio.run(
            call_server(snapshot, command.name, profile, server, fields, request_id)
        )
    except Refused as refused:
        result = DispatchResult(request_id, None, (refused.refusal,))
    return result, snapshot, found.json


def main(argv: Sequence[str] | None = None) -> int:
    result, snapshot, as_json = run(sys.argv[1:] if argv is None else argv)
    document = envelope(result)
    text = json.dumps(document, ensure_ascii=False) if as_json else render(document)
    sys.stdout.write(text + "\n")
    return exit_of(result, snapshot)


if __name__ == "__main__":
    sys.exit(main())
