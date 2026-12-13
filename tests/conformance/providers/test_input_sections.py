"""The index describes JSON structure without copying any item from the content."""

import asyncio
import json
from dataclasses import replace

import pytest
from tests.conformance.providers.test_stage_context import configured, prepare

from mission_control.adapters.providers.deep_agents.delivery import opening
from mission_control.adapters.providers.deep_agents.input_sections import (
    MAX_INDEX_BYTES,
    describe_sections,
)
from mission_control.application.ports.provider_port import ProviderRefused
from mission_control.domain.context.composition_stand_in import compose_step_two
from mission_control.domain.engine.canonical_json import encode_value, hash_bytes, hash_canonical
from mission_control.domain.engine.compiler.manifest_types import NeedDecl
from mission_control.domain.engine.unit_wire import SealedPlanRow


@pytest.mark.parametrize(
    ("raw", "pointer", "reason"),
    [
        (b'{"a":[],"a":[1]}', "/a", "json"),
        (b"\xff", "/a", "json"),
        (b'{"a":NaN}', "/a", "json"),
        (b'{"a":{}}', "/b", "missing_1"),
        (b'{"a":null}', "/a", "shape_1"),
        (b'{"a":"not an object"}', "/a", "shape_1"),
        (b'{"a":[]}', "/a/-", "shape_1"),
        (b'{"a":[]}', "/a/0", "missing_1"),
    ],
)
def test_invalid_guide_stops_delivery(raw, pointer, reason):
    with pytest.raises(ProviderRefused, match=reason):
        describe_sections(raw, [pointer])


def test_bound_index_and_escaped_keys():
    assert describe_sections(b'{"a/b":{"x~z":[]}}', ["/a~1b/x~0z"]) == [
        {"pointer": "/a~1b/x~0z", "kind": "array", "count": 0}
    ]
    with pytest.raises(ProviderRefused, match="size"):
        describe_sections(b" " * MAX_INDEX_BYTES + b"{}", ["/a"])


@pytest.mark.parametrize("placement", ["file", "reference"])
def test_json_sections_reach_only_the_first_message_as_structure(placement):
    f = configured([], 1)
    prepare(f, placement)
    payload = b'{"proof":{"passages":{"untrusted-key":"private phrase"},"questions":[1,2,3]}}'
    digest = hash_bytes(payload)
    f.custody.blobs[digest] = payload
    entry = f.plan.entries[0]
    src = replace(entry.sources[0], hash=digest, size=len(payload))
    want = NeedDecl(opened=True, sections=("/proof/questions", "/proof/passages"))
    chosen = replace(entry, form="from", select=None, needs=want, sources=(src,))
    plan = replace(f.plan, entries=(chosen,))
    raw = encode_value(plan)
    del raw["hash"]
    plan = replace(plan, hash=hash_canonical(raw))
    comp = compose_step_two(f.cfg, SealedPlanRow(raw, plan.hash, "config", 2))

    async def inspect():
        spec = await f.adapter.materialize(f.cfg, comp, None, f.unit, 1)
        delivery = await f.adapter.deliver(spec, plan)
        text, files = await opening(f.custody, spec.ref, delivery.document)
        item = json.loads(f.custody.blobs[delivery.document])["items"][0]
        assert item["sections"] == describe_sections(payload, want.sections)
        assert '"/proof/questions" (array, 3 members)' in text
        assert "untrusted-key" not in text and "private phrase" not in text
        if placement == "file":
            assert files[item["path"]]["content"].encode() == payload
        else:
            assert not files and "open_reference" in text

    asyncio.run(inspect())
