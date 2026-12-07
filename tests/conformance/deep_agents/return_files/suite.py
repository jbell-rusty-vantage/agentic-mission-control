"""Qualification cases for return_files at the installed provider pin."""

from tests.conformance.deep_agents.case_sets import input_entry, submit, tool

from mission_control.domain.agents.agent_configuration import ConfigOutput
from mission_control.domain.engine.canonical_json import hash_bytes


async def verify(fixture, first, exercise):
    name = f"file_{first}"
    out = ConfigOutput(name, "file", "application/octet-stream", False, False, None, ())
    source = b"delivered source"
    entry = await input_entry(fixture, "source", source, "file")
    spec, rows, delivery, state = await exercise(
        "return_files",
        "write_submit_and_collect",
        fixture,
        first + 5,
        outputs=(out,),
        entries=(entry,),
        replies=[
            tool("write_file", file_path="/report", content="artifact"),
            submit(name, "/report"),
        ],
    )
    (delivered,) = delivery["items"]
    assert delivered["path"] == "/inputs/source/source"
    assert state.values["files"][delivered["path"]]["content"].encode() == source
    files = await fixture.adapter.collect(spec.ref)
    assert [(f.path, f.hash) for f in files] == [("/report", hash_bytes(b"artifact"))]
    saved = next(r for r in rows if r.kind == "output_submitted")
    assert await fixture.custody.get(fixture.scope.tenant, saved.body.hash) == b"artifact"
    return {"delivered": delivered["path"], "collected": {f.path: f.hash for f in files}}
