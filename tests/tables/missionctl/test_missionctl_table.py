"""The one runner of the table of `missionctl`'s own refusals, its repeat, and the Socket.IO
binder's connect (specification 01, sections 7.4, 5.8, A6 and 18.5: "each refusal the edge makes is
a case of the edge's table or a walk").

A sixth test file beside 18.2's five, recorded in 01's build questions: 18.4's tables hold none of
these refusals. It holds the Socket.IO binder's connect too, because the binder is one function the
API process serves and no table of its own would hold more.

Each case is one file of `cases/`, named for the behaviour it earns, with a `group`, what is given,
and what is expected. The runner builds what the case gives and compares; it never computes an
expected value. A `{path}` in an expected sentence stands for the file the runner made for the case.

The groups:

- `flags`: an entry's `request` fields (`{name, type, required}`, `type` one of `string`,
  `integer`, `boolean`, `object`) and its `document_field`, and the `argv` after the command's
  name; a document named `{document}` in `argv` is a file the runner writes with the case's
  `document`. Then `refusal` (`{code, reason, why}`), or `fields` and `document`.
- `snapshot`: the `text` of the snapshot file, or none for a file that is missing. Then `refusal`
  (`{code, reason, why, remedy}`).
- `profile`: the `files` of `<home>/.missionctl` (name: text) and `chosen` (`--profile`, or null).
  Then `refusal`, or `server`.
- `server`: `answers`, one for each try: `none` for a server that does not answer, or the envelope
  it answers with; and the entry's `document_field` and `document`, when it has one. Then `sent`
  (what every try carried: `path`, `bearer`, and `parts` of a multipart body),
  `tries`, `waits` (the seconds waited before each later try), and `refusal` (with `kind`,
  `retry_safe` and `remedy`) or `reply`; every try carries one request id
  and the installed client release.
- `connect`: the `auth` of a Socket.IO connection, made through the API's app at `/socket.io`
  (Engine.IO's polling): `token` one of `owner`, `stranger` (signed by another key) or absent, and
  `request_id` as given. Then `accepted: true`, or `refusal` (`{message, code, reason, what}`): the
  connect refused with the code as the message and the envelope as the data.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from email.parser import BytesParser
from email.policy import default as email_policy
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from starlette.applications import Starlette
from tests.support.bound_operations import bind_table_operations
from tests.support.installation_owner import InstallationOwner

from mission_control.adapters.local.local_issuer_keys import (
    LocalIssuerKeys,
    generate_issuer_key,
    mint_credential,
    public_key_set,
)
from mission_control.adapters.local.missionctl_profile import (
    MissionctlProfile,
    ProfileRefused,
    read_profile,
)
from mission_control.application.edge.edge_codes import edge_code_facts
from mission_control.application.edge.operation_dispatcher import OperationDispatcher
from mission_control.application.edge.owner_authority import OwnerAuthority
from mission_control.application.edge.request_verifier import RequestVerifier
from mission_control.application.edge.show_status import InstallationStatus, StatusSources
from mission_control.application.system import system_handlers
from mission_control.application.system.system_surface import SYSTEM_STATUS
from mission_control.domain.surface.edge_types import EntryFacts, Hash, Refused, RegistrySnapshot
from mission_control.domain.surface.materialize import mcp_group
from mission_control.domain.surface.surface_generator import cli_commands
from mission_control.interfaces.cli.missionctl import load_snapshot, read_flags
from mission_control.interfaces.cli.missionctl_client import call_server
from mission_control.interfaces.socketio.socketio_binder import SocketIoBinder
from mission_control.release import RELEASE

HERE = Path(__file__).resolve().parent
CASES = HERE / "cases"
SEED = HERE / "fixtures" / "seed.yaml"
ISSUER = "mc:table"
SUBJECT = "owner"  # the seed file's owner.subject
ENTRY = "walk_entry"
REQUEST_ID = "table.request:1"
SERVER = "http://table.invalid"
TOKEN = "table-token"
Case = dict[str, Any]

TYPES = {name: {"type": name} for name in ("string", "integer", "boolean", "object")}
EMPTY_OBJECT = {"type": "object", "properties": {}, "required": [], "additionalProperties": False}
OWN_KEY = generate_issuer_key()
OTHER_KEY = generate_issuer_key()


def refusal_facts(refusal: Any, keys: list[str]) -> dict[str, Any]:
    return {key: getattr(refusal, key) for key in keys}


# ------------------------------------------------------------------------------ the snapshot


def build_snapshot(case: Case) -> RegistrySnapshot:
    """One entry on `missionctl` with the case's request fields; the codes are the edge's ten."""
    fields = case.get("request", [])
    properties: dict[str, Any] = {
        field["name"]: (field["schema"] if "schema" in field else TYPES[field["type"]])
        for field in fields
    }
    document_field = case.get("document_field")
    if document_field is not None:
        properties[document_field] = {"type": "string", "contentEncoding": "binary"}
    required = [field["name"] for field in fields if field.get("required")]
    if document_field is not None:
        required.append(document_field)
    facts = EntryFacts(
        name=ENTRY,
        mode="read",
        principals=("person",),
        person_only=False,
        features=("mc.observe-explain",),
        owner="Operation dispatcher",
        request_schema={
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        },
        reply_schema=EMPTY_OBJECT,
        summary="A read of the table.",
        group=None,
        surfaces=("api", "cli"),
        document_field=document_field,
        local=False,
        contract_hash=Hash("sha256:" + "0" * 64),
        title="A read of the table",
        description="A read of the table.",
        effect="reads",
        field_notes={},
    )
    codes = {facts.code: facts for facts in edge_code_facts()}
    return RegistrySnapshot("dev", {ENTRY: facts}, codes, Hash("sha256:" + "1" * 64))


# ------------------------------------------------------------------------------ the groups


def run_flags(case: Case, folder: Path) -> None:
    snapshot = build_snapshot(case)
    (command,) = cli_commands(snapshot)
    document_path = folder / "document.yaml"
    if "document" in case:
        document_path.write_bytes(case["document"].encode("utf-8"))  # the exact bytes
    argv = [str(document_path) if word == "{document}" else word for word in case["argv"]]
    if "refusal" in case:
        with pytest.raises(Refused) as refused:
            read_flags(command, snapshot, argv)
        expected = case["refusal"]
        assert refusal_facts(refused.value.refusals[0], list(expected)) == expected
        return
    fields, document = read_flags(command, snapshot, argv)
    assert fields == case["fields"]
    assert document == (case["document"].encode("utf-8") if case.get("document") else None)


def run_snapshot(case: Case, folder: Path) -> None:
    path = folder / "registry.json"
    if case.get("text") is not None:
        path.write_bytes(case["text"].encode("utf-8"))
    with pytest.raises(Refused) as refused:
        load_snapshot(path)
    refusal, expected = refused.value.refusals[0], case["refusal"]
    assert (refusal.code, refusal.reason) == (expected["code"], expected["reason"])
    assert refusal.why == expected["why"].replace("{path}", str(path))
    assert refusal.remedy.text == expected["remedy"]


def run_profile(case: Case, folder: Path) -> None:
    profiles = folder / ".missionctl"
    profiles.mkdir()
    for name, text in (case.get("files") or {}).items():
        (profiles / name).write_text(text, encoding="utf-8")
    if "refusal" in case:
        with pytest.raises(ProfileRefused) as refused:
            read_profile(case.get("chosen"), profiles)
        expected = case["refusal"]
        assert refusal_facts(refused.value.refusal, list(expected)) == expected
        return
    assert read_profile(case.get("chosen"), profiles).server == case["server"]


def parts_of(request: httpx.Request) -> dict[str, str]:
    """The parts of a multipart body, by name, as text."""
    head = f"Content-Type: {request.headers['content-type']}\r\n\r\n".encode()
    message = BytesParser(policy=email_policy).parsebytes(head + request.content)
    return {
        str(part.get_param("name", header="content-disposition")): part.get_payload(
            decode=True
        ).decode("utf-8")
        for part in message.iter_parts()
    }


def run_server(case: Case, folder: Path) -> None:
    answers = list(case["answers"])
    sent: list[dict[str, Any]] = []
    waits: list[float] = []

    def answer(request: httpx.Request) -> httpx.Response:
        carried: dict[str, Any] = {
            "request_id": request.headers["MC-Request-Id"],
            "path": request.url.path,
            "bearer": request.headers.get("Authorization"),
            "client_release": request.headers.get("MC-Client-Release"),
        }
        if request.headers.get("content-type", "").startswith("multipart/form-data"):
            carried["parts"] = parts_of(request)
        sent.append(carried)
        given = answers.pop(0)
        if given == "none":
            raise httpx.ConnectError("no answer", request=request)
        return httpx.Response(200, json=given)

    async def wait(seconds: float) -> None:
        waits.append(seconds)

    snapshot = build_snapshot(case)
    document = case["document"].encode("utf-8") if case.get("document") else None
    profile = MissionctlProfile(server=SERVER, token=TOKEN, kind="owner")
    result = asyncio.run(
        call_server(
            snapshot,
            ENTRY,
            profile,
            SERVER,
            {},
            document,
            REQUEST_ID,
            transport=httpx.MockTransport(answer),
            wait=wait,
        )
    )
    assert len(sent) == case["tries"]
    for carried in sent:
        assert carried["request_id"] == REQUEST_ID
        assert carried["client_release"] == RELEASE
        assert {key: carried.get(key) for key in case["sent"]} == case["sent"]
    assert waits == case["waits"]
    if "refusal" in case:
        expected = dict(case["refusal"])
        remedy = expected.pop("remedy", None)
        (refusal,) = result.refusals
        assert refusal_facts(refusal, list(expected)) == expected
        if remedy is not None:
            assert refusal.remedy.text == remedy
        return
    assert result.request_id == REQUEST_ID
    assert result.refusals == ()
    assert result.reply == case["reply"]


def build_binder() -> SocketIoBinder:
    """The Socket.IO binder over the real dispatcher and verifier: `LocalIssuerKeys` over a key
    set made for the table, `InstallationOwner` over `fixtures/seed.yaml`, `OwnerAuthority`."""

    async def unused_version() -> str | None:
        raise AssertionError("show_status is not called at a connect")

    sources = StatusSources(build_snapshot({}), "dev", False, unused_version, {})
    status = system_handlers.SystemHandlers(InstallationStatus(sources))
    operations = bind_table_operations(
        [
            (
                SYSTEM_STATUS,
                system_handlers.DOMAIN.title,
                mcp_group(SYSTEM_STATUS, system_handlers.DOMAIN),
                status.system_status,
            )
        ],
        "dev",
        edge_code_facts(),
    )

    class Clock:
        def now(self) -> datetime:
            return datetime.now(UTC)

    verifier = RequestVerifier(
        LocalIssuerKeys(public_key_set(OWN_KEY), ISSUER),
        InstallationOwner(SEED, ISSUER),
        OwnerAuthority(),
        Clock(),
    )
    return SocketIoBinder(OperationDispatcher(operations, verifier, {}, ()))


async def connect_through_the_app(auth: dict[str, Any]) -> str:
    """A Socket.IO connect over Engine.IO's polling, through the app the API serves: the open
    packet, then the connect packet with `auth`, then the server's answer to it."""
    app = build_binder().wrap(Starlette())
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://table") as client:
        opened = await client.get("/socket.io/", params={"EIO": "4", "transport": "polling"})
        params = {"EIO": "4", "transport": "polling", "sid": json.loads(opened.text[1:])["sid"]}
        await client.post("/socket.io/", params=params, content="40" + json.dumps(auth))
        answered = await asyncio.wait_for(client.get("/socket.io/", params=params), 10)
    (packet,) = [part for part in answered.text.split("\x1e") if part.startswith("4")]
    return packet


def run_connect(case: Case, folder: Path) -> None:
    auth = dict(case.get("auth") or {})
    token = auth.pop("token", None)
    now = datetime.now(UTC)
    if token == "owner":
        auth["token"] = mint_credential(OWN_KEY, ISSUER, SUBJECT, now, timedelta(hours=1))
    elif token == "stranger":
        auth["token"] = mint_credential(OTHER_KEY, ISSUER, SUBJECT, now, timedelta(hours=1))
    packet = asyncio.run(connect_through_the_app(auth))
    if case.get("accepted"):
        assert packet.startswith("40"), packet
        assert "sid" in json.loads(packet[2:]), packet
        return
    assert packet.startswith("44"), packet
    error = json.loads(packet[2:])
    expected = case["refusal"]
    assert error["message"] == expected["message"]
    envelope = error["data"]
    assert envelope["request_id"]
    (refusal,) = envelope["refusals"]
    assert {key: refusal[key] for key in ("code", "reason", "what")} == {
        key: expected[key] for key in ("code", "reason", "what")
    }


RUNNERS = {
    "flags": run_flags,
    "snapshot": run_snapshot,
    "profile": run_profile,
    "server": run_server,
    "connect": run_connect,
}


def list_cases() -> list[Any]:
    found = []
    for path in sorted(CASES.glob("*.yaml")):
        case = yaml.safe_load(path.read_text(encoding="utf-8"))
        found.append(pytest.param(case, id=f"{case['group']}:{path.stem}"))
    return found


@pytest.mark.parametrize("case", list_cases())
def test_missionctl_table(case: Case, tmp_path: Path) -> None:
    RUNNERS[case["group"]](case, tmp_path)
