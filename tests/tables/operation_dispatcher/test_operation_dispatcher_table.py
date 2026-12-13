"""The one runner of the edge's table of cases (specification 01, section 18.4): the Request
verifier and the Operation dispatcher, with `repeat_passing` and `dispatch_local`.

Each case is one file of `cases/`, named for the behaviour it earns, with a `group`, what is given,
and what is expected. The runner builds what the case gives and compares; it never computes an
expected value.

The verifier is built as 18.4 says: `LocalIssuerKeys` over a key set made for the table (two
Ed25519 keys are made when the runner loads, so that no private key is committed; the key set holds
the first), the fixture owner, `OwnerAuthority`, and a clock at `now` (the
case's, or 2026-11-30T12:00:00Z). The issuer is `mc:table`.

What a case gives:

- `token`: absent for the owner's credential, signed with the table's first key (`iss`
  `mc:table`, `sub` the seed file's owner, `aud` `mission-control`, `iat` 10 seconds before `now`,
  `exp` an hour after); null for none; or a mapping of what differs from it: `key: other` (signed
    with the second key, which the key set lacks), `iss`, `sub`, `aud`, and `iat` and `exp` in
  seconds from `now`.
- `entries`: the registry's entries. Each has `name`, and where it differs: `mode` (read),
  `principals` ([person, agent]), `person_only`, `surfaces` ([api, mcp, cli]), `group`
  (system when `mcp` is a surface), `request` and `reply` (types, as in the registry's
  table: a word, or `{dataclass: <name>, fields: [{name, type, default?}]}`; by default no field,
  and one field `ok: bool`), `document_field`, and `handler`: a list of steps, one for each call,
  the last repeated. A step is `{reply: {...}}`, `{refusal: {code, reason}}`, `{refusals: [...]}`,
  `{raise: StoreUnavailable | ServiceUnavailable | RuntimeError, reason | text}`, or `{echo: true}`
  (a reply of one field `document`, the hex of the request's document field). Also the spec's
  `limits` (`{<field path>: [{range: [low, high]} | {length: [low, high]} | {one_of: [...]} |
  {given_with: <field>}]}`), `needs` and `refuses`, where a case exercises them.
- `release` (dev): the current snapshot's release; `earlier`: `{<release>: [entries]}`.
- `codes`: refusal codes besides the edge's ten, each `{code, kind}`; a handler's refusal takes
  its kind from them.
- `guards`: a list of `{refuse: {code, reason}}` or `{allow: true}`.
- `authority`: the authority the verifier resolves for the caller (the owner's by default), e.g.
  `{grant: scoped, operations: [...]}` for a scoped person.
- `local_operation`: `{name, request, handler}` for `dispatch_local`.
- `call`: `via` (`dispatch`, `dispatch_with_retry`, `authenticate`, `dispatch_local`), `name`,
  `mode` (read), `transport` (api), `client_release`, `request_id`, `fields` ({}; any JSON
  value: the body as the binder read it), `document` (a
  text, its UTF-8 bytes), `document_hex`, or `document_fill: {byte, count}`; `what` for
  `authenticate`.

What a case expects: `reply` (the envelope's reply, exactly), or `refusals` (each listed field of
each refusal, in order), or `context` (`authenticate`: `tenant`, `subject`, `kind`, `authority`);
`request_id` (exactly, or `minted`: a UUID of version 7 other than the one stated); `handler`
(`calls`, `request_ids`, `operations`, `requests`); `guards_called`; `waits` (the waits of
`repeat_passing`);
`log` (each listed field of each JSON line of the logger `mission_control.edge`, in order, every
line holding the result's request id, `exception` naming the type a line carries); and
`not_in_envelope` (a text the envelope must not hold). Whatever a case expects, every call of a
handler must carry the result's request id (7.6, invariant 4).
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Mapping
from dataclasses import field, make_dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
import yaml
from joserfc import jwt
from joserfc.jwk import OKPKey
from tests.support.bound_operations import TableBinding, bind_table_operations, table_spec
from tests.support.installation_owner import InstallationOwner

from mission_control.adapters.local.local_issuer_keys import LocalIssuerKeys
from mission_control.application.edge.edge_codes import edge_code_facts, edge_refusal
from mission_control.application.edge.local_dispatch import dispatch_local
from mission_control.application.edge.operation_dispatcher import OperationDispatcher
from mission_control.application.edge.owner_authority import OwnerAuthority
from mission_control.application.edge.request_verifier import RequestVerifier
from mission_control.application.ports.faults import ServiceUnavailable, StoreUnavailable
from mission_control.domain.surface.constraints import Constraint, GivenWith, Length, OneOf, Range
from mission_control.domain.surface.edge_types import (
    Actor,
    CallContext,
    CodeFacts,
    Hash,
    LocalOperation,
    Presented,
    Refusal,
    Refused,
    Remedy,
)
from mission_control.domain.surface.materialize import BoundOperation, Operations
from mission_control.domain.surface.operation_registry import code_facts
from mission_control.domain.surface.surface_generator import envelope, refusal_json, to_json

HERE = Path(__file__).resolve().parent
CASES = HERE / "cases"
FIXTURES = HERE / "fixtures"
ISSUER = "mc:table"
NOW = "2026-11-30T12:00:00+00:00"
Case = dict[str, Any]

_WORDS: dict[str, Any] = {
    "str": str,
    "int": int,
    "bool": bool,
    "bytes": bytes,
    "UUID": UUID,
}


def make_key() -> dict[str, Any]:
    key = OKPKey.generate_key("Ed25519")
    document = dict(key.as_dict(private=True))
    document["kid"] = key.thumbprint()
    return document


KEYS = {"issuer": make_key(), "other": make_key()}
_PUBLIC = dict(OKPKey.import_key(KEYS["issuer"]).as_dict(private=False))
KEY_SET = {"keys": [{**_PUBLIC, "kid": KEYS["issuer"]["kid"], "use": "sig", "alg": "EdDSA"}]}


def build_type(expression: Any) -> Any:
    if isinstance(expression, str):
        return _WORDS[expression]
    fields = []
    for item in expression.get("fields", []):
        if "default" in item:
            fields.append((item["name"], build_type(item["type"]), field(default=item["default"])))
        else:
            fields.append((item["name"], build_type(item["type"])))
    return make_dataclass(expression["dataclass"], fields, frozen=True)


EMPTY_REQUEST = {"dataclass": "Request", "fields": []}
OK_REPLY = {"dataclass": "Reply", "fields": [{"name": "ok", "type": "bool"}]}
ECHO_REPLY = {"dataclass": "Echo", "fields": [{"name": "document", "type": "str"}]}


class Seen:
    """What the handlers and the guards were given, for the case's expectations."""

    def __init__(self) -> None:
        self.calls = 0
        self.request_ids: list[str] = []
        self.operations: list[str | None] = []
        self.requests: list[Any] = []
        self.guards: list[int] = []
        self.waits: list[float] = []


def build_refusal(item: Mapping[str, Any], kinds: Mapping[str, str]) -> Refusal:
    code = item["code"]
    return Refusal(
        code=code,
        reason=item.get("reason"),
        where="",
        what=f"table: {code}",
        why=item.get("why", "the table's refusal"),
        retry_safe=False,
        remedy=Remedy(text="the table's remedy"),
        see=f"refusal:{code}",
        kind=kinds.get(code, "fixable"),
        fingerprint=Hash("sha256:" + "0" * 64),
        detail_ref=None,
    )


def _plain(value: Any) -> Any:
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    return value


def run_step(step: Mapping[str, Any], reply: type, request: Any, kinds: Mapping[str, str]) -> Any:
    if "reply" in step:
        return reply(**step["reply"])
    if "refusal" in step:
        return build_refusal(step["refusal"], kinds)
    if "refusals" in step:
        return tuple(build_refusal(item, kinds) for item in step["refusals"])
    if "echo" in step:
        document = next(v for v in vars(request).values() if isinstance(v, bytes))
        return reply(document=document.hex())
    fault = step["raise"]
    if fault == "StoreUnavailable":
        raise StoreUnavailable(step["reason"])
    if fault == "ServiceUnavailable":
        raise ServiceUnavailable(step["reason"])
    raise RuntimeError(step["text"])


def build_entry(item: Mapping[str, Any], seen: Seen, kinds: Mapping[str, str]) -> TableBinding:
    surfaces = frozenset(item.get("surfaces", ["api", "mcp", "cli"]))
    steps = item.get("handler", [{"reply": {"ok": True}}])
    default_reply = ECHO_REPLY if any("echo" in step for step in steps) else OK_REPLY
    reply = build_type(item.get("reply", default_reply))

    async def handler(call: CallContext, request: Any) -> Any:
        step = steps[min(seen.calls, len(steps) - 1)]
        seen.calls += 1
        seen.request_ids.append(call.request_id)
        seen.operations.append(call.operation)
        seen.requests.append({key: _plain(value) for key, value in vars(request).items()})
        return run_step(step, reply, request, kinds)

    spec = table_spec(
        item["name"],
        mode=item.get("mode", "read"),
        principals=frozenset(item.get("principals", ["person", "agent"])),
        person_only=item.get("person_only", False),
        request=build_type(item.get("request", EMPTY_REQUEST)),
        reply=reply,
        surfaces=surfaces,
        document_field=item.get("document_field"),
    )
    group = item.get("group", "system" if "mcp" in surfaces else None)
    return spec, "Operation dispatcher", group, handler


class Guard:
    def __init__(self, index: int, spec: Mapping[str, Any], seen: Seen, kinds: Mapping[str, str]):
        self.index, self.spec, self.seen, self.kinds = index, spec, seen, kinds

    async def allows(self, call: CallContext, operation: BoundOperation, request: Any) -> Any:
        self.seen.guards.append(self.index)
        if "refuse" in self.spec:
            return build_refusal(self.spec["refuse"], self.kinds)
        return None


class GivenAuthority:
    """The authority a case gives the caller, in place of the owner's."""

    def __init__(self, authority: Mapping[str, Any]) -> None:
        self.authority = dict(authority)

    async def resolve(self, row: Any, subject: Any) -> Mapping[str, Any]:
        return self.authority


class Clock:
    def __init__(self, now: datetime) -> None:
        self.moment = now

    def now(self) -> datetime:
        return self.moment


def mint(case: Case, now: datetime) -> str | None:
    if "token" in case and case["token"] is None:
        return None
    spec = case.get("token") or {}
    private = KEYS["other" if spec.get("key") == "other" else "issuer"]
    issued = now + timedelta(seconds=spec.get("iat", -10))
    claims = {
        "iss": spec.get("iss", ISSUER),
        "sub": spec.get("sub", "owner"),
        "aud": spec.get("aud", "mission-control"),
        "iat": int(issued.timestamp()),
        "exp": int((now + timedelta(seconds=spec.get("exp", 3600))).timestamp()),
    }
    header = {"alg": "EdDSA", "typ": "JWT", "kid": private["kid"]}
    return jwt.encode(header, claims, OKPKey.import_key(private), algorithms=["EdDSA"])


def build_limit(rule: Mapping[str, Any]) -> Constraint:
    if "range" in rule:
        return Range(*rule["range"])
    if "length" in rule:
        return Length(*rule["length"])
    if "one_of" in rule:
        return OneOf(tuple(rule["one_of"]))
    return GivenWith(rule["given_with"])


def spec_extras(item: Mapping[str, Any]) -> dict[str, Any]:
    extras: dict[str, Any] = {}
    if "limits" in item:
        extras["constraints"] = {
            path: tuple(build_limit(rule) for rule in rules)
            for path, rules in item["limits"].items()
        }
    if "needs" in item:
        extras["needs"] = tuple(item["needs"])
    if "refuses" in item:
        extras["refuses"] = tuple(item["refuses"])
    return extras


def build_operations(
    items: list[Any], seen: Seen, kinds: Mapping[str, str], release: str, codes: list[CodeFacts]
) -> Operations:
    extras = {item["name"]: spec_extras(item) for item in items}
    bindings = (build_entry(item, seen, kinds) for item in items)
    return bind_table_operations(bindings, release, codes, extras)


def document_of(call: Mapping[str, Any]) -> bytes | None:
    if "document" in call:
        return str(call["document"]).encode("utf-8")
    if "document_hex" in call:
        return bytes.fromhex(call["document_hex"])
    if "document_fill" in call:
        fill = call["document_fill"]
        return bytes([fill["byte"]]) * fill["count"]
    return None


async def run_case(
    case: Case, seen: Seen, *, read_contract: Any = None
) -> tuple[str, dict[str, Any] | None, Any]:
    now = datetime.fromisoformat(case.get("now", NOW))
    kinds = {item["code"]: item["kind"] for item in case.get("codes", [])}
    call = case.get("call", {})
    fields = call.get("fields", {})
    document = document_of(call)
    if call.get("via") == "dispatch_local":
        spec = case["local_operation"]
        reply = build_type(spec.get("reply", OK_REPLY))
        steps = spec["handler"]

        def local(request: Any) -> Any:
            return run_step(steps[0], reply, request, kinds)

        operation = LocalOperation(spec["name"], build_type(spec["request"]), None, local)
        codes = [facts.code for facts in edge_code_facts()] + list(kinds)
        result = dispatch_local(operation, fields, document, call.get("request_id"), codes=codes)
        return result.request_id, dict(envelope(result)), None
    codes = list(edge_code_facts())
    codes += [
        code_facts(i["code"], "table", i["kind"], False, "m.", "r.") for i in case.get("codes", [])
    ]
    operations = build_operations(
        case.get("entries", []), seen, kinds, case.get("release", "dev"), codes
    )
    earlier = {
        release: build_operations(items, Seen(), kinds, release, codes).snapshot
        for release, items in case.get("earlier", {}).items()
    }
    verifier = RequestVerifier(
        LocalIssuerKeys(KEY_SET, ISSUER),
        InstallationOwner(FIXTURES / "seed.yaml", ISSUER),
        GivenAuthority(case["authority"]) if "authority" in case else OwnerAuthority(),
        Clock(now),
    )

    async def wait(seconds: float) -> None:
        seen.waits.append(seconds)

    guards = tuple(Guard(i, g, seen, kinds) for i, g in enumerate(case.get("guards", [])))
    dispatcher = OperationDispatcher(
        operations, verifier, earlier, guards, wait=wait, read_contract=read_contract
    )
    presented = Presented(
        token=mint(case, now),
        transport=call.get("transport", "api"),
        client_release=call.get("client_release"),
        request_id=call.get("request_id"),
    )
    via = call.get("via", "dispatch")
    if via == "authenticate":
        request_id, outcome = await dispatcher.authenticate(presented, call["what"])
        if isinstance(outcome, Refusal):
            return request_id, {"request_id": request_id, "refusals": [refusal_json(outcome)]}, None
        return request_id, None, outcome
    send = dispatcher.dispatch if via == "dispatch" else dispatcher.dispatch_with_retry
    result = await send(call["name"], call.get("mode", "read"), presented, fields, document)
    return result.request_id, dict(envelope(result)), None


def check_request_id(case: Case, request_id: str) -> None:
    expected = case["request_id"]
    if expected == "minted":
        assert UUID(request_id).version == 7
        assert request_id != case.get("call", {}).get("request_id")
    else:
        assert request_id == expected


def check_log(case: Case, records: list[logging.LogRecord], request_id: str) -> None:
    lines = [json.loads(record.getMessage()) for record in records]
    assert len(lines) == len(case["log"]), lines
    for expected, line, record in zip(case["log"], lines, records, strict=True):
        assert line["request_id"] == request_id
        for key, value in expected.items():
            if key == "exception":
                assert record.exc_info is not None and record.exc_info[0] is not None
                assert record.exc_info[0].__name__ == value
            else:
                assert line[key] == value, key


def list_cases() -> list[Any]:
    found = []
    for path in sorted(CASES.glob("*.yaml")):
        case = yaml.safe_load(path.read_text(encoding="utf-8"))
        found.append(pytest.param(case, id=f"{case['group']}:{path.stem}"))
    return found


@pytest.mark.parametrize("case", list_cases())
def test_operation_dispatcher_table(case: Case, caplog: pytest.LogCaptureFixture) -> None:
    seen = Seen()
    caplog.set_level(logging.INFO, logger="mission_control.edge")
    request_id, sent, context = asyncio.run(run_case(case, seen))
    records = [r for r in caplog.records if r.name == "mission_control.edge"]
    if "reply" in case:
        assert sent is not None and "refusals" not in sent, sent
        assert sent["reply"] == case["reply"]
    if "refusals" in case:
        assert sent is not None and "reply" not in sent, sent
        assert len(sent["refusals"]) == len(case["refusals"]), sent
        for expected, refusal in zip(case["refusals"], sent["refusals"], strict=True):
            for key, value in expected.items():
                assert refusal[key] == value, key
    if "context" in case:
        assert isinstance(context, CallContext)
        assert str(context.tenant) == case["context"]["tenant"]
        assert str(context.subject) == case["context"]["subject"]
        assert context.actor_chain[-1].kind == case["context"]["kind"]
        assert to_json(context.authority) == case["context"]["authority"]
    if sent is not None:
        assert sent["request_id"] == request_id
    if "request_id" in case:
        check_request_id(case, request_id)
    assert all(given == request_id for given in seen.request_ids), seen.request_ids
    if "handler" in case:
        expected = case["handler"]
        assert seen.calls == expected["calls"]
        if "request_ids" in expected:
            assert seen.request_ids == expected["request_ids"]
        if "operations" in expected:
            assert seen.operations == expected["operations"]
        if "requests" in expected:
            assert seen.requests == expected["requests"]
    if "guards_called" in case:
        assert seen.guards == case["guards_called"]
    if "waits" in case:
        assert seen.waits == case["waits"]
    if "log" in case:
        check_log(case, records, request_id)
    if "not_in_envelope" in case:
        assert case["not_in_envelope"] not in json.dumps(sent)


@pytest.mark.asyncio
async def test_handler_cannot_raise_an_edge_refusal_into_the_dispatch_result() -> None:
    """A handler's exception still goes through result validation."""
    name = "show_thing"
    operations = build_operations([{"name": name}], Seen(), {}, "dev", list(edge_code_facts()))
    handler = AsyncMock(side_effect=Refused(edge_refusal("PERSON_ONLY", name)))
    operation = replace(operations.by_name[name], handler=handler)
    operations = replace(operations, by_name={name: operation})
    verifier = AsyncMock()
    call = verifier.verify.return_value
    call.actor_chain = (SimpleNamespace(kind="person"),)
    call.for_operation = Mock(return_value=call)
    dispatcher = OperationDispatcher(operations, verifier, {}, ())
    result = await dispatcher.dispatch(
        name, "read", Presented("token", "api", None, None), {}, None
    )

    handler.assert_awaited_once()
    assert result.reply is None
    assert [refusal.code for refusal in result.refusals] == ["INTERNAL_ERROR"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "grant", "reason"),
    [("agent", "owner", None), ("person", "scoped", "not_tenant_owner"), ("person", "owner", "")],
)
async def test_an_owner_only_operation_checks_the_kind_before_the_owner(
    kind: str, grant: str, reason: str | None
) -> None:
    """Defect: an agent on an owner-only, person-only act is told about the owner, not the kind."""
    name = "store_thing"
    item = {"name": name, "mode": "act", "principals": ["person"], "person_only": True}
    item["needs"] = ["owner"]
    operations = build_operations([item], Seen(), {}, "dev", list(edge_code_facts()))
    verifier = AsyncMock()
    call = CallContext(
        "tenant", "local", "subject", (Actor("subject", kind),), {"grant": grant}, "id", "api", None
    )
    verifier.verify.return_value = call
    dispatcher = OperationDispatcher(operations, verifier, {}, ())
    result = await dispatcher.dispatch(name, "act", Presented("t", "api", None, None), {}, None)
    if reason == "":
        assert result.refusals == () and result.reply is not None
        return
    (refusal,) = result.refusals
    assert (refusal.code, refusal.reason) == ("PERSON_ONLY", reason)


def _needs_dispatcher(
    item: Mapping[str, Any], call: CallContext, *, production: bool = True
) -> OperationDispatcher:
    operations = build_operations([dict(item)], Seen(), {}, "dev", list(edge_code_facts()))
    verifier = AsyncMock()
    verifier.verify.return_value = call
    return OperationDispatcher(operations, verifier, {}, (), production=production)


def _person_call(
    transport: str, authority: Mapping[str, Any], *, chain: tuple[Actor, ...] | None = None
) -> CallContext:
    actors = chain if chain is not None else (Actor("subject", "person"),)
    return CallContext(
        "tenant",
        "local",
        "subject",
        actors,
        dict(authority),
        "id",
        transport,
        None,
    )


SIGNED = {"grant": "owner", "passkey": "key", "act": "act"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("chain", "refused"),
    [
        ((Actor("subject", "person"),), False),
        ((Actor("other", "person"),), True),
        ((Actor("subject", "person"), Actor("agent", "agent")), True),
    ],
)
async def test_needs_self_refuses_anyone_but_the_person_themself(
    chain: tuple[Actor, ...], refused: bool
) -> None:
    """U23: `self` at the edge: one actor, a person, who is the subject; else PERSON_ONLY
    `not_self`, with its own why and remedy."""
    item = {"name": "answer_thing", "mode": "act", "principals": ["person", "agent"]}
    item["needs"] = ["self"]
    dispatcher = _needs_dispatcher(item, _person_call("api", {"grant": "owner"}, chain=chain))
    result = await dispatcher.dispatch(
        "answer_thing", "act", Presented("t", "api", None, None), {}, None
    )
    if not refused:
        assert result.refusals == () and result.reply is not None
        return
    (refusal,) = result.refusals
    assert (refusal.code, refusal.reason) == ("PERSON_ONLY", "not_self")
    assert refusal.why == "This is done by a person for themself, with no agent acting for them."
    assert refusal.remedy.text == "Ask the person to do it themself."


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("transport", "authority", "production", "refused"),
    [
        ("page", SIGNED, True, False),  # confirmed on the page
        ("api", SIGNED, True, True),  # a passkey's words off the page are not a confirmation
        ("page", {"grant": "owner", "passkey": "key"}, True, True),  # no act
        ("api", {"grant": "owner"}, True, True),  # the person over the API, in production
        ("api", {"grant": "owner"}, False, False),  # ... outside production (FV-D268)
        ("mcp", {"grant": "owner"}, False, True),  # FV-D268 is the API alone
    ],
)
async def test_needs_fresh_passkey_and_the_exception_outside_production(
    transport: str, authority: Mapping[str, Any], production: bool, refused: bool
) -> None:
    """U23: `fresh_passkey` is the page, a passkey and an act; `self_outside_production` lets the
    person themself over the API meet it on an installation not marked for production."""
    item = {"name": "set_policy", "mode": "act", "principals": ["person"], "person_only": True}
    item["needs"] = ["fresh_passkey", "self_outside_production"]
    item["surfaces"] = ["api", "mcp", "page"]
    call = _person_call(transport, authority)
    dispatcher = _needs_dispatcher(item, call, production=production)
    presented = Presented("t", transport, None, None)
    result = await dispatcher.dispatch("set_policy", "act", presented, {}, None)
    if not refused:
        assert result.refusals == () and result.reply is not None
        return
    assert [refusal.code for refusal in result.refusals] == ["CONFIRMATION_REQUIRED"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("kind", "refused"), [("tell", False), ("raise_budget", True)])
async def test_needs_by_kind_are_checked_once_the_request_is_read(kind: str, refused: bool) -> None:
    """U23: `needs_by_kind` adds needs for one value of the request's `kind` (control_command's
    raise_budget needs a fresh passkey; tell does not)."""
    item = {
        "name": "command_thing",
        "mode": "act",
        "principals": ["person", "agent"],
        "request": {"dataclass": "Command", "fields": [{"name": "kind", "type": "str"}]},
    }
    operations = build_operations([item], Seen(), {}, "dev", list(edge_code_facts()))
    operation = operations.by_name["command_thing"]
    spec = replace(operation.spec, needs_by_kind={"raise_budget": ("fresh_passkey",)})
    operations = replace(operations, by_name={"command_thing": replace(operation, spec=spec)})
    verifier = AsyncMock()
    verifier.verify.return_value = _person_call("api", {"grant": "owner"})
    dispatcher = OperationDispatcher(operations, verifier, {}, ())
    result = await dispatcher.dispatch(
        "command_thing", "act", Presented("t", "api", None, None), {"kind": kind}, None
    )
    if not refused:
        assert result.refusals == () and result.reply is not None
        return
    assert [refusal.code for refusal in result.refusals] == ["CONFIRMATION_REQUIRED"]


@pytest.mark.parametrize(
    ("version", "expected"),
    [
        (None, ()),
        ("dev", ()),
        ("2.1.0", ()),
        ("2.1.5", ()),
        ("2.1.6", ("control_probe_effect",)),
        ("2.1.7", ("control_probe_effect",)),
        ("2.1.8", ("control_probe_effect", "control_retry_agent")),
        ("3.0.0", ()),
    ],
)
async def test_recovery_offer_matches_handler_access(
    version: str | None, expected: tuple[str, ...]
) -> None:
    from mission_control.domain.surface.compatibility import recovery_controls

    async def observe() -> str | None:
        return version

    assert recovery_controls(version) == expected
    for name in ("control_probe_effect", "control_retry_agent"):
        case: Case = {
            "entries": [{"name": name, "mode": "act", "handler": [{"reply": {"ok": True}}]}],
            "call": {"name": name, "mode": "act"},
        }
        seen = Seen()
        _, answer, _ = await run_case(case, seen, read_contract=observe)
        assert answer is not None
        if name in expected:
            assert seen.calls == 1
        else:
            assert seen.calls == 0
            assert answer["refusals"][0]["code"] == "OPERATION_UNKNOWN"
