"""Qualification cases for return_files at the installed provider pin."""

from tests.conformance.deep_agents.case_sets import submit, tool

from mission_control.domain.engine.canonical_json import hash_bytes
from mission_control.domain.launch.launch_types import StandInOutput


async def verify(fixture, first, exercise):
    name = f"file_{first}"
    out = StandInOutput(name, "file", "application/octet-stream", False, False, None, ())
    spec, rows, _, _ = await exercise(
        "return_files",
        "write_submit_and_collect",
        fixture,
        first + 5,
        outputs=(out,),
        replies=[
            tool("write_file", file_path="/report", content="artifact"),
            submit(name, "/report"),
        ],
    )
    files = await fixture.adapter.collect(spec.ref)
    assert [(f.path, f.hash) for f in files] == [("/report", hash_bytes(b"artifact"))]
    saved = next(r for r in rows if r.kind == "output_submitted")
    assert await fixture.custody.get(fixture.scope.tenant, saved.body.hash) == b"artifact"
