"""Reconstruct a granted Git tree, reject a mismatched base, and apply a real README patch."""

import base64
import hashlib
import json

from tests.conformance.deep_agents.case_sets import input_entry, submit, tool

from mission_control.domain.agents.agent_configuration import ConfigOutput
from mission_control.domain.engine.canonical_json import hash_bytes, write_canonical


def tree(contents):
    def oid(kind, data):
        return hashlib.sha1(
            kind + b" " + str(len(data)).encode() + b"\0" + data, usedforsecurity=False
        ).digest()

    return oid(b"tree", b"100644 README.md\0" + oid(b"blob", contents)).hex()


BEFORE = b"# Original heading\n"
AFTER = b"# Reviewed heading\n"
PATCH = """diff --git a/README.md b/README.md
--- a/README.md
+++ b/README.md
@@ -1 +1 @@
-# Original heading
+# Reviewed heading
"""


def repository():
    return {
        "base_tree": tree(BEFORE),
        "allowed_paths": ["README.md"],
        "files": {"README.md": base64.b64encode(BEFORE).decode()},
    }


def proposal():
    return {
        "base_tree": tree(BEFORE),
        "repository": "repository",
        "patch": "/change.patch",
        "patch_hash": hash_bytes(PATCH.encode()),
        "paths": ["README.md"],
    }


async def verify(fixture, first, exercise):
    source = await input_entry(fixture, "repository", write_canonical(repository()), "inline")
    out = ConfigOutput("change", "code_change", None, True, False, None, ())
    _, rows, _, _ = await exercise(
        "return_code_change",
        "apply_patch_on_granted_tree",
        fixture,
        first + 120,
        outputs=(out,),
        entries=(source,),
        replies=[
            tool("write_file", file_path="/change.patch", content=PATCH),
            submit("change", proposal() | {"base_tree": "0" * 40}),
            submit("change", proposal() | {"paths": ["secret.txt"]}),
            submit("change", proposal()),
        ],
    )
    refusals = [r for r in rows if r.kind == "output_refused"]
    assert len(refusals) == 2
    (saved,) = [r for r in rows if r.kind == "output_submitted"]
    change = json.loads(await fixture.custody.get(fixture.scope.tenant, saved.body.hash))
    assert (change["base_tree"], change["result_tree"], change["paths"]) == (
        tree(BEFORE),
        tree(AFTER),
        ["README.md"],
    )
    assert (
        await fixture.custody.get(fixture.scope.tenant, change["patch"]["hash"]) == PATCH.encode()
    )
    assert base64.b64decode(change["patch"]["data_base64"], validate=True) == PATCH.encode()
    return {
        "base_tree": change["base_tree"],
        "result_tree": change["result_tree"],
        "patch_hash": change["patch"]["hash"],
        "revision_hash": saved.body.hash,
    }
