"""08 A4: one graph, its catalog lock, the sealed bytes and the operator's plan."""

import json
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from mission_control.domain.agents.agent_configuration import (
    ConfigDefect,
    ConfigInvalid,
    build_agent_config,
    encode_agent_config,
    follows_lines,
    parse_agent_config,
    plan_lines,
    standing_text,
)
from mission_control.domain.agents.remote_definitions import lock_definitions
from mission_control.domain.catalog.catalog_items import ToolDefinition
from mission_control.domain.engine.canonical_json import decode_value, encode_value, hash_canonical
from mission_control.domain.engine.compiler.compile_types import (
    CatalogItem,
    EffectiveValue,
    GraphStage,
    LayerValues,
    Lock,
    LockEntry,
    Schema,
)
from mission_control.domain.sandbox.sandbox_configuration import stage_sandbox

TABLE = Path(__file__).parent
FIXTURES = TABLE.parents[1] / "acceptance/data/08_agent_configuration"


@pytest.fixture
def catalog_stage():
    f0 = json.loads((TABLE.parent / "run_configuration/fixtures/f0.json").read_bytes())
    stage = decode_value(GraphStage, f0["graph"]["stages"]["scan"])
    doc = yaml.safe_load((FIXTURES / "manifests/ac3.yaml").read_bytes())["workflow"]["stages"][0]
    entries, items = {}, {}

    def put(ref, body, definitions=None):
        digest = hash_canonical(body)
        entries[ref] = LockEntry(ref, ref, digest, definitions)
        items[ref] = CatalogItem(ref, digest, "active", True, True, True, body)

    for path in sorted((FIXTURES / "items").glob("*/*.yaml")):
        catalog = yaml.safe_load(path.read_bytes())
        if "body" in catalog:
            put(catalog["ref"], catalog["body"])
    server = "mcp_server:fixture@1"
    body = {**items[server].body, "headers": {"X-Key": "fixture_key"}}
    pin = lock_definitions((ToolDefinition("lookup", "Read fixture releases", {"type": "object"}),))
    put(server, body, pin)
    put("provider:deep_agents@0.7.43", {})
    report = replace(
        stage.outputs[0],
        name="report",
        form="text",
        media_type="text/markdown",
        schema=None,
        facts=(),
        checks=(),
    )
    stage = replace(stage, outputs=(report, *stage.outputs[1:]))
    env = dict(stage.environment.values)
    for setting, value in items[doc["agent_profile"]].body["settings"].items():
        env[setting] = EffectiveValue(value, "agent_profile")
    env["provider"] = EffectiveValue("provider:deep_agents@0.7.43", "harness_profile")
    stage = replace(
        stage,
        address="research",
        kind_fields={key: doc[key] for key in ("agent_profile", "harness_profile", "instruction")},
        environment=LayerValues(env),
    )
    return stage, Lock(hash_canonical(entries), entries), items


def test_sealed_configuration(catalog_stage):
    cfg = build_agent_config(*catalog_stage)
    old = json.loads((TABLE / "effective_configuration.json").read_bytes())
    assert encode_value(parse_agent_config(json.dumps(old).encode())) == old
    # 1.1 (10, 7.4; FV-D263): a stage with no recipe is sealed with the installation's default.
    fresh = dict(
        old,
        version="1.1",
        sandbox=encode_value(stage_sandbox({})),
        outputs=[
            dict(item, max_bytes=bound)
            for item, bound in zip(old["outputs"], (20000, 65536, 65536, 65536), strict=True)
        ],
    )
    assert encode_value(cfg) == fresh
    data = encode_agent_config(cfg)
    assert data == encode_agent_config(build_agent_config(*catalog_stage))
    assert parse_agent_config(data) == cfg


@pytest.mark.parametrize("placement", ["file", "reference"])
def test_new_document_binding_seals_receiver_guidance(catalog_stage, placement):
    stage, lock, items = catalog_stage
    original = build_agent_config(stage, lock, items)
    assert original.input_guide is None
    binding = replace(stage.bindings[0], placements=(placement,))
    cfg = build_agent_config(replace(stage, bindings=(binding,)), lock, items)
    assert cfg.input_guide == "evidence@1"
    assert parse_agent_config(encode_agent_config(cfg)) == cfg
    assert encode_agent_config(replace(cfg, input_guide=None)) == encode_agent_config(original)


@pytest.mark.parametrize(
    "path", sorted((TABLE / "cases").glob("*/*.json")), ids=lambda path: path.stem
)
def test_case(catalog_stage, path):
    case = json.loads(path.read_bytes())
    stage, lock, items = catalog_stage
    group = path.parent.name
    if group == "build_defect":
        check_defect(stage, lock, items, case)
    elif group == "parse":
        check_invalid(build_agent_config(stage, lock, items), case)
    elif group == "standing":
        cfg = build_agent_config(stage, lock, items)
        assert standing_text(cfg) == case["expect"]
    elif group == "forward":
        cfg = build_agent_config(stage, lock, items)
        data = {**encode_value(cfg), **case["update"]}
        assert parse_agent_config(json.dumps(data).encode()) == replace(cfg, version=case["expect"])
    elif group == "follows":
        assert list(follows_lines(case["follows"])) == case["expect"]
    else:
        cfg = build_agent_config(stage, lock, items)
        hook = cfg.hooks[0]
        observe, rewrite = case["other_actions"]
        cfg = replace(
            cfg,
            hooks=(hook, replace(hook, match=None, action=observe), replace(hook, action=rewrite)),
            dropped={"hooks": tuple(case["dropped"])},
        )
        if "model_body" in case:  # 10, 5.8: a vendor model names the key it is called with
            cfg = replace(cfg, model=replace(cfg.model, body=case["model_body"]))
        assert encode_value(plan_lines(cfg, case["address"])) == case["expect"]


def check_invalid(cfg, case):
    doc = encode_value(cfg)
    if "remove" in case:
        del doc[case["remove"]]
    elif "number" in case:
        doc["model"]["body"]["invalid"] = float(case["number"])
    elif "path" in case:
        parent = doc
        *ancestors, key = case["path"].split("/")
        for part in ancestors:
            parent = parent[int(part) if isinstance(parent, list) else part]
        parent[key] = case["value"]
    data = case.get("raw", json.dumps(doc)).encode()
    with pytest.raises(ConfigInvalid) as error:
        parse_agent_config(data)
    assert error.value.reason == case["expect"]


def check_defect(stage, lock, items, case):
    change, ref = case["change"], case["ref"]
    if change == "remove_lock":
        del lock.entries[ref]
    elif change == "remove_item":
        del items[ref]
    elif change == "change_hash":
        items[ref] = replace(items[ref], hash=hash_canonical("changed"))
    elif change == "wrong_item_ref":
        items[ref] = replace(items[ref], ref="mcp_server:other@1")
    elif change == "break_definitions":
        lock.entries[ref] = replace(
            lock.entries[ref], tool_definitions={"tools": [], "hash": "changed"}
        )
    elif change == "select_hook":
        stage.environment.values["capabilities"] = EffectiveValue([ref], "stage")
    elif change == "remove_model":
        del stage.environment.values["model"]
    elif change == "schema_hash":
        body = {"document": {"type": "string"}}
        digest = hash_canonical(body)
        lock.entries[ref] = LockEntry(ref, ref, digest)
        items[ref] = CatalogItem(ref, digest, "active", True, True, True, body)
        schema = Schema(ref, hash_canonical("different"), body["document"])
        stage = replace(stage, outputs=(replace(stage.outputs[0], schema=schema),))
    with pytest.raises(ConfigDefect) as error:
        build_agent_config(stage, lock, items)
    assert (error.value.reason, error.value.ref) == (case["expect"], ref)


# --- GH-200: a roster subagent on a model of its own --------------------------------------------

SOL = {"kind": "vendor", "vendor": "openai", "model": "gpt-6.2-sol", "key": "openai_api_key"}
TERRA = {"kind": "vendor", "vendor": "openai", "model": "gpt-6.1-terra", "key": "openai_api_key"}
HAIKU = {
    "kind": "vendor",
    "vendor": "anthropic",
    "model": "claude-haiku-5-5",
    "key": "anthropic_api_key",
}


def with_roster(catalog_stage, child_body, **env_extra):
    """The fixture stage on Sol, with one roster profile on a model of `child_body`."""
    stage, lock, items = catalog_stage

    def put(ref, body):
        digest = hash_canonical(body)
        lock.entries[ref] = LockEntry(ref, ref, digest)
        items[ref] = CatalogItem(ref, digest, "active", True, True, True, body)

    put("model:sol@1", SOL)
    put("model:child@1", child_body)
    put("agent_profile:reader@1", {"settings": {"model": "model:child@1"}})
    env = dict(stage.environment.values)
    env["model"] = EffectiveValue("model:sol@1", "stage")
    env["roster"] = EffectiveValue(
        [{"use": "agent_profile:reader@1", "name": "reader", "description": "Reads."}], "workflow"
    )
    for name, value in env_extra.items():
        env[name] = EffectiveValue(value, "workflow")
    return replace(stage, environment=LayerValues(env)), lock, items


def test_same_vendor_cheaper_subagent_keeps_the_stage_key(catalog_stage):
    from mission_control.domain.agents.agent_configuration import child_configuration
    from mission_control.domain.agents.secret_names import secret_names
    from mission_control.domain.sandbox.sandbox_configuration import hosts_of

    stage, lock, items = with_roster(catalog_stage, TERRA)
    cfg = build_agent_config(stage, lock, items)
    (child,) = cfg.roster
    assert child.model is not None and child.model.ref == "model:child@1"
    assert child.model.hash == lock.entries["model:child@1"].hash
    assert parse_agent_config(encode_agent_config(cfg)) == cfg
    assert child_configuration(cfg, child).model == child.model
    # Nothing is added to what the stage is called with.
    assert secret_names(cfg) == ("fixture_key", "openai_api_key")
    assert "api.openai.com" not in hosts_of(cfg)
    assert plan_lines(cfg, "research").leaves[-1] == (
        "Stage `research`'s subagent `reader` (`agent_profile:reader@1`) runs on "
        "`model:child@1`, with the stage model's key `openai_api_key` at `api.openai.com`."
    )


def test_other_vendor_subagent_adds_its_key_and_host_to_the_seal(catalog_stage):
    from mission_control.domain.agents.secret_names import secret_names
    from mission_control.domain.sandbox.sandbox_configuration import hosts_of

    cfg = build_agent_config(*with_roster(catalog_stage, HAIKU))
    assert secret_names(cfg) == ("anthropic_api_key", "fixture_key", "openai_api_key")
    assert "api.anthropic.com" in hosts_of(cfg)
    assert plan_lines(cfg, "research").leaves[-1] == (
        "Stage `research`'s subagent `reader` (`agent_profile:reader@1`) runs on "
        "`model:child@1` and adds the key `anthropic_api_key`, sent to `api.anthropic.com`."
    )


def test_a_profile_on_the_stage_model_seals_as_before(catalog_stage):
    stage, lock, items = with_roster(catalog_stage, SOL)
    body = {"settings": {"model": "model:sol@1"}}
    lock.entries["agent_profile:reader@1"] = replace(
        lock.entries["agent_profile:reader@1"], hash=hash_canonical(body)
    )
    items["agent_profile:reader@1"] = replace(
        items["agent_profile:reader@1"], body=body, hash=hash_canonical(body)
    )
    cfg = build_agent_config(stage, lock, items)
    assert cfg.roster[0].model is None
    assert "model" not in encode_value(cfg)["roster"][0]


@pytest.mark.parametrize(
    "extra", [{"same_model": True}, {"capabilities": []}], ids=["same_model", "capabilities"]
)
def test_still_wider(catalog_stage, extra):
    stage, lock, items = with_roster(catalog_stage, TERRA, **extra)
    if "capabilities" in extra:
        body = {"settings": {"model": "model:child@1", "capabilities": ["skill:ac-notes@1"]}}
        lock.entries["agent_profile:reader@1"] = replace(
            lock.entries["agent_profile:reader@1"], hash=hash_canonical(body)
        )
        items["agent_profile:reader@1"] = replace(
            items["agent_profile:reader@1"], body=body, hash=hash_canonical(body)
        )
    with pytest.raises(ConfigDefect) as error:
        build_agent_config(stage, lock, items)
    assert (error.value.reason, error.value.ref) == ("subagent_wider", "agent_profile:reader@1")
