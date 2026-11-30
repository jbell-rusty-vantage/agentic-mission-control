"""The one runner of the table of `missionctl`'s own refusals and of the Socket.IO connect
(specification 01, sections 7.4, 18.2 file 4 and 18.5: each refusal the edge makes is a case).

Each case is one file of `cases/`, named for the behaviour it earns, with a `group`, what is given,
and what is expected. The runner builds what the case gives and compares; it never computes an
expected value.

The groups:

- `flags`: an entry's `request` fields (`{name, type, required}`, `type` one of `string`,
  `integer`, `boolean`) and its `document_field`, and the `argv` after the command's name; a
  document named `{document}` in `argv` is a file the runner writes with the case's `document`.
  Then `refusal` (`{code, reason, why}`), or `fields` and `document`.
- `profile`: the `files` of `<home>/.missionctl` (name: text) and `chosen` (`--profile`, or null).
  Then `refusal`, or `server`.
- `server`: `answers`, one for each try: `none` for a server that does not answer, or the envelope
  it answers with. Then `tries`, `waits` (the seconds waited before each later try), and
  `refusal` (with `kind`, `retry_safe` and `remedy`) or `reply`; every try carries one request id.
- `connect`: the `auth` of a Socket.IO connection: `token` one of `owner`, `stranger` (signed by
  another key) or absent, and `request_id` as given. Then `refusal` (`{message, code, reason,
  what}`), the connect refused with the code as the message and the envelope as the data.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from socketio.exceptions import ConnectionRefusedError as SocketConnectionRefused

from mission_control.adapters.local.local_issuer_keys import (
    LocalIssuerKeys,
    generate_issuer_key,
    mint_credential,
    public_key_set,
)
from mission_control.adapters.local.seed_principals import SeedPrincipals
from mission_control.application.edge.edge_codes import edge_code_facts
from mission_control.application.edge.operation_dispatcher import OperationDispatcher
from mission_control.application.edge.owner_authority import OwnerAuthority
from mission_control.application.edge.request_verifier import RequestVerifier
from mission_control.application.edge.show_status import (
    StatusSources,
    make_show_status,
    show_status_entry,
)
from mission_control.domain.surface.edge_types import EntryFacts, Hash, RegistrySnapshot
from mission_control.domain.surface.operation_registry import OperationRegistry
from mission_control.domain.surface.surface_generator import cli_commands
from mission_control.interfaces.cli.missionctl import (
    Profile,
    Refused,
    call_server,
    read_flags,
    read_profile,
)
from mission_control.interfaces.socketio.socketio_binder import SocketIoBinder

HERE = Path(__file__).resolve().parent
CASES = HERE / "cases"
SEED = HERE / "fixtures" / "seed.yaml"
ISSUER = "mc:table"
SUBJECT = "owner"  # the seed file's owner.subject
ENTRY = "walk_entry"
REQUEST_ID = "table.request:1"
Case = dict[str, Any]

TYPES = {
    "string": {"type": "string"},
    "integer": {"type": "integer"},
    "boolean": {"type": "boolean"},
}
OWN_KEY = generate_issuer_key()
OTHER_KEY = generate_issuer_key()


def refusal_facts(refusal: Any, keys: list[str]) -> dict[str, Any]:
    return {key: getattr(refusal, key) for key in keys}


# ------------------------------------------------------------------------------ the snapshot


def build_snapshot(case: Case) -> RegistrySnapshot:
    """One entry on `missionctl` with the case's request fields; the codes are the edge's ten."""
    fields = case.get("request", [])
    properties: dict[str, Any] = {field["name"]: TYPES[field["type"]] for field in fields}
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
        reply_schema={
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        },
        summary="A read of the table.",
        group=None,
        surfaces=("api", "cli"),
        document_field=document_field,
        local=False,
        contract_hash=Hash("sha256:" + "0" * 64),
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
        assert refusal_facts(refused.value.refusal, list(expected)) == expected
        return
    fields, document = read_flags(command, snapshot, argv)
    assert fields == case["fields"]
    assert document == (case["document"].encode("utf-8") if case.get("document") else None)


def run_profile(case: Case, folder: Path) -> None:
    profiles = folder / ".missionctl"
    profiles.mkdir()
    for name, text in (case.get("files") or {}).items():
        (profiles / name).write_text(text, encoding="utf-8")
    if "refusal" in case:
        with pytest.raises(Refused) as refused:
            read_profile(case.get("chosen"), profiles)
        expected = case["refusal"]
        assert refusal_facts(refused.value.refusal, list(expected)) == expected
        return
    assert read_profile(case.get("chosen"), profiles).server == case["server"]


def run_server(case: Case, folder: Path) -> None:
    answers = list(case["answers"])
    seen: list[str] = []
    waits: list[float] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["MC-Request-Id"])
        given = answers.pop(0)
        if given == "none":
            raise httpx.ConnectError("no answer", request=request)
        return httpx.Response(200, json=given)

    async def wait(seconds: float) -> None:
        waits.append(seconds)

    snapshot = build_snapshot({})
    profile = Profile(server="http://table.invalid", token="table-token", kind="owner")
    result = asyncio.run(
        call_server(
            snapshot,
            ENTRY,
            profile,
            profile.server,
            {},
            None,
            REQUEST_ID,
            transport=httpx.MockTransport(answer),
            wait=wait,
        )
    )
    assert len(seen) == case["tries"]
    assert seen == [REQUEST_ID] * case["tries"]
    assert waits == case["waits"]
    assert result.request_id == REQUEST_ID
    if "refusal" in case:
        expected = dict(case["refusal"])
        remedy = expected.pop("remedy", None)
        (refusal,) = result.refusals
        assert refusal_facts(refusal, list(expected)) == expected
        if remedy is not None:
            assert refusal.remedy.text == remedy
        return
    assert result.refusals == ()
    assert result.reply == case["reply"]


def build_binder() -> SocketIoBinder:
    """The Socket.IO binder over the real dispatcher and verifier: `LocalIssuerKeys` over a key
    set made for the table, `SeedPrincipals` over `fixtures/seed.yaml`, `OwnerAuthority`."""

    def no_sources() -> StatusSources:
        raise AssertionError("show_status is not called at a connect")

    registry = OperationRegistry()
    registry.register(show_status_entry(make_show_status(no_sources)))
    snapshot = registry.snapshot("dev", edge_code_facts())

    class Clock:
        def now(self) -> datetime:
            return datetime.now(UTC)

    verifier = RequestVerifier(
        LocalIssuerKeys(public_key_set(OWN_KEY), ISSUER),
        SeedPrincipals.from_file(SEED, ISSUER),
        OwnerAuthority(),
        Clock(),
    )
    return SocketIoBinder(OperationDispatcher(registry, verifier, snapshot, {}, ()))


def run_connect(case: Case, folder: Path) -> None:
    auth = dict(case.get("auth") or {})
    token = auth.pop("token", None)
    now = datetime.now(UTC)
    if token == "owner":
        auth["token"] = mint_credential(OWN_KEY, ISSUER, SUBJECT, now, timedelta(hours=1))
    elif token == "stranger":
        auth["token"] = mint_credential(OTHER_KEY, ISSUER, SUBJECT, now, timedelta(hours=1))
    binder = build_binder()
    with pytest.raises(SocketConnectionRefused) as refused:
        asyncio.run(binder.connect("table-sid", {}, auth))
    expected = case["refusal"]
    error_args = refused.value.error_args
    assert error_args["message"] == expected["message"]
    envelope = error_args["data"]
    assert envelope["request_id"]
    (refusal,) = envelope["refusals"]
    assert {key: refusal[key] for key in ("code", "reason", "what")} == {
        key: expected[key] for key in ("code", "reason", "what")
    }


RUNNERS = {
    "flags": run_flags,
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
