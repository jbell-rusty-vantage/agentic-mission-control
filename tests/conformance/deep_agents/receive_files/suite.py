"""Qualification cases for receive_files at the installed provider pin."""

from dataclasses import replace
from unittest.mock import patch

from tests.conformance.deep_agents.case_sets import tool
from tests.conformance.deep_agents.cell_evidence import case_source

from mission_control.adapters.providers.deep_agents.scripted_model import ScriptedChatModel
from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.engine.sealed_plan import PlanEntry, PlanSource


async def verify(fixture, first, exercise):
    async def input_entry(binding, data, placement):
        digest = await fixture.custody.put(fixture.scope.tenant, data, "text/plain")
        return PlanEntry(
            binding,
            "from",
            None,
            (
                PlanSource(
                    "inputs.source",
                    None,
                    None,
                    "source",
                    digest,
                    len(data),
                    "text/plain",
                    placement,
                ),
            ),
        )

    for i, (placement, data) in enumerate(
        (
            ("file", b"file content"),
            ("inline", b"inline content"),
            ("inline", b"whole input " * 20000),
            (None, b""),
        )
    ):
        entries = () if placement is None else (await input_entry("topic", data, placement),)
        replies = (
            [tool("read_file", file_path="/inputs/topic/source"), {"text": "read"}]
            if placement == "file"
            else [{"text": "read"}]
        )
        requests = []
        original = ScriptedChatModel._chunks

        def capture(model, messages, requests=requests, original=original):
            requests.append(next(m.text for m in messages if m.type == "human"))
            yield from original(model, messages)

        with patch.object(ScriptedChatModel, "_chunks", capture):
            _input_spec, rows, document, state = await exercise(
                "receive_files",
                ("file_input", "inline_input", "large_inline_input", "no_inputs")[i],
                fixture,
                first + i,
                replies=replies,
                entries=entries,
            )
        text = (
            "File topic: /inputs/topic/source"
            if placement == "file"
            else "Input topic:\n" + data.decode()
            if placement == "inline"
            else "No inputs."
        )
        assert state.values["messages"][0].content == text
        assert requests == [text] * len(replies)
        opening = next(r for r in rows if r.key.startswith("message:mc:opening"))
        assert opening.body.hash == hash_bytes(text.encode())
        if placement is not None:
            assert document["items"][0]["hash"] == hash_bytes(data)
        if placement == "file":
            assert state.values["files"]["/inputs/topic/source"]["content"] == "file content"
            assert any(
                m.type == "tool" and "file content" in str(m.content)
                for m in state.values["messages"]
            )
    from tests.conformance.deep_agents.selected_delivery import verify_selected_delivery

    selection = await verify_selected_delivery(fixture.adapter, fixture.custody, _input_spec)
    _, _, delivered, state = await exercise(
        "receive_files",
        "selected_and_absent",
        fixture,
        first + 11,
        entries=selection,
        replies=[tool("read_file", file_path="/inputs/chosen/report"), {"text": "ok"}],
        reference_inputs=case_source("selected_delivery.py"),
    )
    selected, absent = delivered["items"]
    expected = b'{"a":1,"b":2}'
    assert state.values["files"][selected["path"]]["content"].encode() == expected
    assert absent["placement"] == "absent" and "/inputs/missing/report" not in state.values["files"]
    sources = []
    for stage in ("left", "right"):
        entry = await input_entry("children", stage.encode(), "file")
        sources.append(replace(entry.sources[0], unit=f"parent/{stage}", output="report"))
    _, _, collected, state = await exercise(
        "receive_files",
        "collected_files",
        fixture,
        first + 10,
        replies=[{"text": "ok"}],
        entries=(PlanEntry("children", "collect", None, tuple(sources)),),
    )
    for item, stage in zip(collected["items"], ("left", "right"), strict=True):
        path = f"/inputs/children/{stage}/report"
        assert item["path"] == path
        assert state.values["files"][path]["content"] == stage
