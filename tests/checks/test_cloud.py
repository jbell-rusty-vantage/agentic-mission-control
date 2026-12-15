"""Defect: a disposable cloud launch crosses its scope or duplicates work after reply loss."""

import base64
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4, uuid5

import httpx
import pytest
from joserfc import jwt
from joserfc.jwk import KeySet
from tools.dev import cloud, cloud_knowledge, cloud_launch, cloud_stack, runs

from mission_control.adapters.knowledge.operations import KnowledgeOperations
from mission_control.adapters.local.export_routes import ExportRoutes
from mission_control.application.run.knowledge_port import KnowledgeFailure
from mission_control.domain.engine.canonical_json import hash_bytes, hash_canonical
from mission_control.domain.engine.compiler.knowledge_contracts import KnowledgeCatalog


@pytest.fixture
def lab(tmp_path):
    folder = tmp_path / "mc"
    folder.mkdir(mode=0o700)
    (tmp_path / "ks").mkdir(mode=0o700)
    cloud_knowledge.prepare_issuer(folder)
    task = {
        "state": str(tmp_path),
        "project": "disposable-belllabs-" + uuid4().hex[:16],
        "format": 1,
        "roots": {"mc": str(cloud_stack.ROOT), "db": str(tmp_path / "contract")},
        "workspace": str(tmp_path / "contract/workspace"),
        "tenant": str(uuid4()),
        "installationId": str(uuid4()),
        "ksPort": 17000,
        "release": "0.15.0",
    }
    catalog = cloud_knowledge.expected_catalog(task["tenant"], task["installationId"])
    ready = {
        "url": "http://127.0.0.1:17000",
        "release": task["release"],
        "check": "enforce",
        "installationId": task["installationId"],
        "tenant": task["tenant"],
        "profile": catalog["profile"],
        "application": "ai-engineer",
        "binding": "aiengineer-postgres",
        "schema": cloud_knowledge.SCHEMA,
        "pin": hash_canonical(catalog),
        "catalog": catalog,
    }
    cloud_stack.write_json(tmp_path / "ks/ready.json", ready)
    return SimpleNamespace(
        state=tmp_path,
        task=task,
        folder=folder,
        seed={"tenant": {"id": str(uuid4())}, "owner": {"principal": str(uuid4())}},
    )


def test_status_derives_the_public_half_instead_of_trusting_the_jwk_field(lab):
    key = lab.folder / "knowledge-key.json"
    doc = json.loads(key.read_bytes())
    doc["d"] = cloud_knowledge.generate_issuer_key()["d"]
    cloud_stack.write_json(key, doc)
    with pytest.raises(cloud_stack.CloudRefused, match="ISSUER_CHANGED"):
        cloud_knowledge.workflow(lab)


def test_status_requires_the_exact_issuer_and_does_not_recreate_keys(lab):
    key = lab.folder / "knowledge-key.json"
    key.unlink()
    with pytest.raises(cloud_stack.CloudRefused, match="ISSUER_KEY_MISSING"):
        cloud_knowledge.workflow(lab)
    assert not key.exists()
    cloud_stack.write_json(key, cloud_knowledge.generate_issuer_key())
    with pytest.raises(cloud_stack.CloudRefused, match="ISSUER_CHANGED"):
        cloud_knowledge.workflow(lab)


@pytest.mark.parametrize("name", ["issuer.json", "knowledge-key.json", "workflow.json"])
def test_shared_signing_or_binding_files_are_refused(lab, name):
    route = cloud_knowledge.workflow(lab)
    cloud_knowledge.check_files(lab, route, install=True)
    (lab.folder / "other").hardlink_to(lab.folder / name)
    with pytest.raises(cloud_stack.CloudRefused, match="PRIVATE_FILE_REQUIRED"):
        cloud_knowledge.check_files(lab, cloud_knowledge.workflow(lab))


def test_do_not_allocate_or_resume_on_a_reserved_ks_port(monkeypatch):
    task = {"ksPort": 55432, "apiPort": 55433}
    reserved = cloud_stack._ks_ports(task)
    monkeypatch.setattr(cloud_stack.stack, "is_port_free", lambda _: True)
    assert cloud_stack.stack.choose_port(55432, set(reserved)) == 55434
    env = {
        "MC_LOCAL_POSTGRES_PORT": "55434",
        "MC_LOCAL_TEMPORAL_PORT": "7233",
        "MC_LOCAL_OBJECT_STORAGE_PORT": "8333",
    }
    for offset, (_, setting) in enumerate(cloud_stack.stack.PROCESSES.values()):
        env[setting] = f"127.0.0.1:{8700 + offset}"
    cloud_stack._check_ports(task, env)
    for key, value in (("MC_API_BIND", "127.0.0.1:55432"), ("MC_LOCAL_POSTGRES_PORT", "55433")):
        with pytest.raises(cloud_stack.CloudRefused, match="PORT_COLLISION"):
            cloud_stack._check_ports(task, {**env, key: value})


@pytest.mark.parametrize(
    ("other_socket", "plugins", "temporary"),
    [(False, True, True), (False, False, False), (True, True, False)],
)
def test_public_image_build_keeps_the_local_engine(monkeypatch, other_socket, plugins, temporary):
    def query(command, *, env, **kwargs):
        isolated = env.get("DOCKER_CONFIG") == "temporary"
        if command[1] == "context":
            value = "unix:///other" if isolated and other_socket else "unix:///socket"
        elif command[1] == "info":
            value = "engine"
        else:
            value = "version" if plugins else ""
        return SimpleNamespace(returncode=0, stdout=value)

    monkeypatch.setattr(cloud_stack.stack.subprocess, "run", query)
    env = {"DOCKER_CONFIG": "desktop"}
    client = cloud_stack.stack._public_build_client(env, "temporary")
    assert client["DOCKER_CONFIG"] == ("temporary" if temporary else "desktop")
    assert env == {"DOCKER_CONFIG": "desktop"}


def test_build_does_not_cross_engines(monkeypatch):
    outputs = ["unix:///socket", "unix:///socket", "compose", "buildx", "one", "two"]
    run = Mock(side_effect=[SimpleNamespace(returncode=0, stdout=x) for x in outputs])
    monkeypatch.setattr(cloud_stack.stack.subprocess, "run", run)
    with pytest.raises(cloud_stack.stack.StackError, match="identity"):
        cloud_stack.stack._public_build_client({}, "temporary")


def test_fixed_step_code_omits_stack_diagnostics():
    error = cloud_stack.stack.StackError("docker compose up --detach --build failed: never-return")
    assert cloud.stack_failure(error) == "EXIT_BUILD_OR_START_FAILED"
    assert cloud.stack_failure(cloud_stack.stack.StackError("never-return")) == "STACK_FAILURE"


def test_bindings_are_separate_and_pinned(lab):
    route = cloud_knowledge.workflow(lab)
    assert KnowledgeCatalog.load(route).principal != lab.seed["owner"]["principal"]
    cloud_knowledge.check_files(lab, route, install=True)
    cloud_knowledge.check_files(lab, route)
    assert not (lab.folder / "exports.json").exists()
    route["routes"] = ["paid"]
    with pytest.raises(cloud_stack.CloudRefused, match="KNOWLEDGE_BINDING_CHANGED"):
        cloud_knowledge.check_files(lab, route, install=True)


def test_native_opt_in_requires_distinct_actor_and_contract(lab):
    lab.task["nativeProfile"] = "candidate"
    with pytest.raises(cloud_stack.CloudRefused, match="NATIVE_GRANT_DRIFT"):
        cloud_knowledge.workflow(lab)
    ready = lab.state / "ks/ready.json"
    cloud_stack.write_json(ready, {**json.loads(ready.read_bytes()), "nativeProfile": "candidate"})
    route = cloud_knowledge.workflow(lab)
    cloud_knowledge.check_files(lab, route, install=True)
    candidate = json.loads((lab.folder / "candidate.json").read_bytes())
    export = ExportRoutes.load(lab.folder / "exports.json").resolve(
        route["mc_tenant"], "ai-engineer", "knowledge"
    )
    assert candidate["subject"] == "mc-worker"
    assert export.knowledge["subject"] == "mc-publisher"
    assert candidate["native_contract"]["name"] == "evidence-report-candidate"
    assert export.knowledge["native_contract"]["name"] == "evidence-report-admission"
    assert candidate["pinned_schema"] == export.knowledge["pinned_schema"] == cloud_knowledge.SCHEMA


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("check", "warn"),
        ("release", "0.14.0"),
        ("tenant", str(uuid4())),
        ("schema", {"digest": hash_canonical("installer")}),
        ("url", "https://other.invalid"),
        ("pin", hash_canonical("different")),
        ("profile", hash_canonical("different")),
    ],
)
def test_ready_cannot_change_the_expected_identity(lab, field, value):
    path = lab.state / "ks/ready.json"
    cloud_stack.write_json(path, {**json.loads(path.read_bytes()), field: value})
    with pytest.raises(cloud_stack.CloudRefused, match="DRIFT"):
        cloud_knowledge.workflow(lab)


async def test_probe_uses_distinct_credentials_and_rejects_stale_scope(lab, monkeypatch):
    route = cloud_knowledge.workflow(lab)
    public = json.loads((lab.folder / "issuer.json").read_bytes())
    assert all("d" not in key for key in public["jwks"]["keys"])
    keys = KeySet.import_key_set(public["jwks"])
    dispatches = set()

    async def inspect(request):
        token = request.headers["Authorization"].removeprefix("Bearer ")
        signed = jwt.decode(token, keys, algorithms=["EdDSA"])
        claims = signed.claims
        assert claims["dispatchId"] not in dispatches
        dispatches.add(claims["dispatchId"])
        if request.url.path.endswith("/describe"):
            assert request.method == "GET" and signed.header["typ"] == "ks-knowledge-operation+jwt"
            assert claims["effect"] is None and claims["operations"] == ["knowledge.describe"]
            return httpx.Response(
                200,
                json={
                    "protocolVersions": ["ks.knowledge_operation.v2"],
                    "pinnedSchema": cloud_knowledge.SCHEMA,
                    "application": "ai-engineer",
                    "binding": "aiengineer-postgres",
                    "operations": ["knowledge.describe"],
                },
            )
        assert request.url.path == "/knowledge-operation/v2/workflow"
        assert (
            signed.header["typ"] == "ks-knowledge-workflow+jwt" and claims["action"] == "describe"
        )
        if claims["tenant"] != route["ks_tenant"] or claims["catalog"] != route["catalog_hash"]:
            return httpx.Response(403, json={"code": "SCOPE_DENIED"})
        return httpx.Response(
            200, json={"pin": route["catalog_hash"], "offers": route["catalog"]["offers"]}
        )

    original = httpx.AsyncClient

    def scoped(**kwargs):
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        return original(transport=httpx.MockTransport(inspect), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", scoped)
    await cloud_knowledge.probe(route, negative=True)
    assert len(dispatches) == 4
    with pytest.raises(KnowledgeFailure, match="SCOPE_DENIED"):
        KnowledgeOperations(route).credential("knowledge.apply", {}, "dispatch", None)


def test_secret_import_is_exact_host_limited_and_redacted(lab, monkeypatch):
    fake = Mock()
    monkeypatch.setattr(cloud_launch, "client", lambda *args, **kwargs: fake)
    raw = {"SECOND_OPENAI_API_KEY": "synthetic-" + str(uuid4())}
    with pytest.raises(cloud_stack.CloudRefused, match="LIVE_PROFILE_REQUIRED"):
        cloud.import_selected(lab, ["openai_api_key"], raw)
    lab.task["providerProfile"] = "live"
    for values in ({}, {**raw, "EXTRA": "missing"}, {"SECOND_OPENAI_API_KEY": ""}):
        with pytest.raises(cloud_stack.CloudRefused, match="SECRET_INPUT_REQUIRED"):
            cloud.import_selected(lab, ["openai_api_key"], values)
    fake.call.assert_not_called()
    item = {"name": "openai_api_key", "state": "active", "hosts": ["api.openai.com"]}
    last = {"page": {"more": False, "next": None}}
    fake.call.side_effect = [
        {**last, "secrets": []},
        {"created": True, "hosts": item["hosts"]},
        {**last, "secrets": [item]},
    ]
    assert cloud.import_selected(lab, ["openai_api_key"], raw) == {
        "active": {"openai_api_key": ["api.openai.com"]}
    }
    assert fake.call.call_args_list[1].args == (
        "access_secret_put",
        {"name": "openai_api_key", "hosts": item["hosts"], "value": raw["SECOND_OPENAI_API_KEY"]},
    )
    fake.call.side_effect = [
        {"secrets": [{"name": "first"}], "page": {"more": True, "next": "first"}},
        {**last, "secrets": [{**item, "hosts": ["other.invalid"]}]},
    ]
    with pytest.raises(cloud_stack.CloudRefused, match="SECRET_REVIEW_REQUIRED"):
        cloud.import_selected(lab, ["openai_api_key"], raw)
    fake.call.assert_called_with("access_secret_list", {"after": "first"})
    fake.call.side_effect = [{**last, "secrets": [item]}] * 2
    cloud.import_selected(lab, ["openai_api_key"], raw)
    assert sum(call.args[0] == "access_secret_put" for call in fake.call.call_args_list) == 1


def test_no_unexpected_store_or_existing_stack(lab, monkeypatch):
    folder = lab.state / "another-installation"
    folder.mkdir()
    cloud_stack.write_json(lab.state / "task.json", lab.task)
    monkeypatch.setattr(cloud_stack, "FOLDER", folder)
    monkeypatch.setattr(cloud_stack.stack, "find_tree", lambda: cloud_stack.ROOT)
    with pytest.raises(cloud_stack.CloudRefused, match="FRESH_CLONE_REQUIRED"):
        cloud_stack.CloudStack(lab.state, create=True)
    assert not list(folder.iterdir())
    for field, value in (("project", "other"), ("state", str(folder)), ("workspace", str(folder))):
        cloud_stack.write_json(lab.state / "task.json", {**lab.task, field: value})
        with pytest.raises(cloud_stack.CloudRefused, match="TASK_MISMATCH"):
            cloud_stack.CloudStack(lab.state)
    with pytest.raises(cloud_stack.CloudRefused, match="STACK_DATABASE_REQUIRED"):
        cloud_stack._guard_addresses({"DEV_DATABASE_TARGET": "other"}, "example")
    with pytest.raises(cloud_stack.CloudRefused, match="STACK_DATABASE_REQUIRED"):
        cloud_stack._guard_addresses(
            {
                "MC_PRODUCTION": "false",
                "MC_INSTALLATION": "belllabs-local",
                "MC_DATABASE_URL_ADMIN": "postgresql://example.invalid:5432/mission_control",
            },
            "example",
        )


class LaunchAPI:
    """Record synthetic calls and recover a held approval after a lost start."""

    def __init__(self):
        self.calls = []
        self.state = "pending"
        self.run = str(uuid4())
        self.approval = str(uuid4())
        self.tenant = uuid4()
        self.operation = str(uuid4())
        self.plan = {name: [] for name in cloud_launch.SECTIONS}
        self.plan.update(
            stages=[{"address": "quota", "kind": "knowledge", "provider": None, "model": None}],
            configuration_hash=hash_canonical("configuration"),
            renderer_version=1,
        )
        self.plan.update(plan_hash=hash_canonical(self.plan), run_id=self.run, left_out=[])
        self.submit_ids = set()
        self.started = False
        self.approved = 0

    def caller(self, lab, reviewer=False):
        return SimpleNamespace(
            call=lambda *args, **kwargs: self.call(*args, reviewer=reviewer, **kwargs)
        )

    def call(self, operation, fields, document=None, *, reviewer, request_id=None):
        self.calls.append((operation, reviewer))
        if operation == "workflow_compose":
            if b"paid" in document:
                return {"outcome": "refused"}
            assert request_id
            return {
                "outcome": "passed",
                "check": {
                    "workflow_id": str(uuid5(self.tenant, request_id)),
                    "lock": {"hash": hash_bytes(document)},
                },
            }
        if operation == "launch_submit":
            self.submit_ids.add(request_id)
            return {**self.plan, "approval_state": "pending", "approval_id": self.approval}
        if operation == "launch_approval":
            return {**self.plan, "state": self.state}
        if operation == "launch_plan":
            return self.plan
        if operation == "launch_approve":
            if not reviewer:
                raise runs.Refused("person", ("PERSON_ONLY",))
            if fields["plan_hash"] != self.plan["plan_hash"]:
                raise runs.Refused("changed", ("CONFIGURATION_MISMATCH",))
            self.approved += 1
            self.state = "approved"
            return {"state": self.state}
        if operation == "launch_start":
            if self.state == "pending":
                raise runs.Refused("pending", ("APPROVAL_REQUIRED",))
            self.started = True
            self.state = "used"
            raise runs.Disconnected("lost reply")
        if operation == "run_show":
            return {
                "status": "ended" if self.started else "pending",
                "accepted": True,
                "result": "completed",
            }
        if operation == "run_units":
            return {"units": [{"address": "quota", "attempt": 1}]}
        if operation == "run_output":
            assert reviewer
            knowledge = {
                "id": self.operation,
                "operation": "quota_lookup@1",
                "state": "completed",
                "usage": {"settled": True, "usage": {"micros": 0}},
                "receipt": hash_canonical(["finish", self.operation]),
            }
            return {
                "state": "available",
                "revision": {
                    "revision_id": "first",
                    "revision": 1,
                    "size": len(cloud_knowledge.EXPECTED),
                    "hash": hash_bytes(cloud_knowledge.EXPECTED),
                    "stated": {"knowledge": knowledge},
                },
            }
        if operation == "run_output_body":
            if not reviewer:
                return {"state": "absent"}
            answer = cloud_knowledge.EXPECTED
            return {
                "state": "available",
                "total_bytes": len(answer),
                "revision_ref": "first",
                "next_offset": None,
                "hash": hash_bytes(answer),
                "data_base64": base64.b64encode(answer).decode(),
            }
        raise AssertionError(operation)


def test_human_submission_never_reviews_or_starts(lab, monkeypatch):
    api = LaunchAPI()
    monkeypatch.setattr(cloud_launch, "client", api.caller)
    assert cloud_launch.mission(lab, None, None)["approval"] == "pending"
    assert not any(
        reviewer or name in {"launch_start", "launch_approve"} for name, reviewer in api.calls
    )
    lab.task["providerProfile"] = "live"
    with pytest.raises(cloud_stack.CloudRefused, match="SYNTHETIC_ONLY"):
        cloud_launch.verify(lab)


def test_approval_and_start_lose_no_authority_on_retry(lab, monkeypatch):
    api = LaunchAPI()
    monkeypatch.setattr(cloud_launch, "client", api.caller)
    with pytest.raises(runs.Disconnected):
        cloud_launch.verify(lab)
    result = cloud_launch.verify(lab)
    assert api.approved == 1 and len(api.submit_ids) == 1
    assert json.loads((lab.folder / "verified.json").read_bytes()) == result
    assert result["answerDigest"] == hash_bytes(cloud_knowledge.EXPECTED)
    assert result["operationId"] == api.operation
    assert result["receipt"] == hash_canonical(["finish", api.operation])
    cloud_launch.mission(lab, None, None)
    assert len(api.submit_ids) == 2


@pytest.mark.parametrize(
    ("usage", "reused", "accepted"),
    [(None, None, False), (None, "previous", True), ({"micros": 1}, "previous", False)],
)
def test_receipt_requires_free_or_explicit_reuse(lab, usage, reused, accepted):
    api = LaunchAPI()
    api.started = True
    reviewer = api.caller(lab, reviewer=True)
    original = reviewer.call

    def revise(operation, locator):
        reply = original(operation, locator)
        if operation == "run_output":
            knowledge = reply["revision"]["stated"]["knowledge"]
            knowledge["usage"]["usage"] = usage
            knowledge["reused"] = reused
        return reply

    reviewer.call = revise
    if accepted:
        assert (
            cloud_launch._reopen(api.caller(lab), reviewer, api.run)["operationId"] == api.operation
        )
    else:
        with pytest.raises(cloud_stack.CloudRefused, match="RECEIPT_MISMATCH"):
            cloud_launch._reopen(api.caller(lab), reviewer, api.run)


def test_skill_copies_agree():
    root = Path(__file__).resolve().parents[2]
    skill = Path("skills/mc-cloud/SKILL.md")
    assert (root / ".agents" / skill).read_bytes() == (root / ".claude" / skill).read_bytes()
