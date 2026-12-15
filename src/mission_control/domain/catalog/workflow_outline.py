"""What a published workflow's manifest shows an author: each stage's activation, input bindings,
output contracts and kind's own fields, and the stage-graph patterns the whole graph uses.

Search (21, owner 2026-12-09, extended the same day): a published workflow is a worked example of
the manifest language, so its index rows carry the words an author searches for ("join all",
"map", "loop until", "placement file", "contract profile") and its stage rows carry the exact
syntax. The pattern names follow the atlas's families (activation, routing and failure; bindings
and placement; fan-out, reduction and composition; iteration and human review; operators and the
parallel swarm). Pure: the same manifest value gives the same outline.
"""

from collections.abc import Mapping
from typing import Any

# Every pattern word an outline can name, grouped as the atlas groups its examples. `orient`
# lists them so a caller knows what to search for.
PATTERNS: Mapping[str, tuple[str, ...]] = {
    "stage kinds": (
        "agent",
        "checkpoint",
        "operator",
        "map",
        "loop",
        "call",
        "subgraph",
        "effect",
        "knowledge",
        "wait",
        "batch",
    ),
    "activation, routing and failure": (
        "after",
        "join all",
        "join any",
        "join first",
        "join all_settled",
        "join group",
        "join quorum",
        "when",
        "route exclusive",
        "route multi",
        "route else",
        "on_fail route",
        "on_fail fail",
        "on_fail hold",
        "on_reject",
        "attempts",
        "fail_fast",
    ),
    "bindings and placement": (
        "workflow input",
        "binding from",
        "binding collect",
        "binding from_any",
        "optional binding",
        "placement inline",
        "placement file",
        "placement both",
        "placement reference",
        "map item",
        "loop carry",
        "previous output",
    ),
    "graph shape": ("single stage", "chain", "fan-out", "fan-in", "parallel roots", "diamond"),
    "fan-out, reduction and composition": (
        "map complete_when",
        "map max_concurrency",
        "map tolerate_failures",
        "call workflow",
        "reduce with operator",
    ),
    "iteration and human review": (
        "loop until",
        "loop carry",
        "loop on_exhausted",
        "signed review",
        "review packet",
        "export after review",
    ),
    "contracts": (
        "output text",
        "output structured",
        "output file",
        "output collection",
        "output code_change",
        "output receipt",
        "output schema",
        "contract profile",
        "output facts",
        "output checks",
        "export",
    ),
    "agents": (
        "agent profile",
        "harness profile",
        "workflow profile",
        "stage model",
        "mixed models",
        "subagents",
        "skills",
        "mcp server",
    ),
}

# How an agent stage receives each input placement, as the Deep Agents provider delivers it
# (adapters/providers/deep_agents/delivery.py). `orient` lists them beside the patterns.
PLACEMENTS: Mapping[str, str] = {
    "inline": "the first message contains the text or model-supported media for this binding. "
    "It counts against the window",
    "both": "deliver inline and as a file. An explicit open still requires read_file",
    "file": "the bytes are written to /inputs/<binding>/<output> in the sandbox "
    "(a collect binding adds the source stage: /inputs/<binding>/<stage>/<output>), and the first "
    "message names the path as 'File <binding>: <path>'",
    "reference": "nothing enters the window or the sandbox; the first message names a handle as "
    "'Reference <binding>: <handle>', which the agent reads through the open_reference tool",
    "select": "with any placement, a JSON pointer narrows the input to one part before delivery; "
    "a pointer that matches nothing delivers nothing",
    "absent": "an optional binding whose producer gave nothing is left out of the first message",
}

# How an agent submits each output form through `submit_output(output, value, stated)`, as the
# Deep Agents provider checks it (adapters/providers/deep_agents/kernel/submit.py). A refused
# submission returns OUTPUT_INVALID to the agent, which may submit again.
FORMS: Mapping[str, str] = {
    "text": "value is the text itself, nonempty; stored as text/plain unless the contract names "
    "a media type",
    "structured": "value is a JSON value matching the output's schema; stored as canonical JSON",
    "collection": "value is a JSON array of rows, each matching the output's schema",
    "file": "value is the path of a file the agent wrote in its sandbox (e.g. "
    "/workspace/report.md); its bytes are stored, not the path",
    "code_change": "value is {base_tree, repository, patch, patch_hash, paths}, patch naming a "
    "patch file in the workspace; it is verified against the pinned base before it is stored",
    "receipt": "value is {source, revision, target}, naming an operation this attempt committed; "
    "the stored output is the verified evidence of that operation",
}
_SPECIFIC = {
    "agent": ("agent_profile", "harness_profile", "role", "rubric"),
    "operator": ("operator", "params"),
    "call": ("workflow",),
    "checkpoint": ("packet", "reviewers", "rejudge_edit"),
    "map": ("over", "max_items", "complete_when", "max_concurrency", "tolerate_failures"),
    "loop": ("until", "max_iterations", "patience", "session", "on_exhausted", "carry"),
    "effect": ("effect",),
    "knowledge": ("operation", "params"),
    "wait": ("for", "timeout"),
}
_LIMIT = 300


def _rows(value: object) -> list[Mapping[str, Any]]:
    return [r for r in value if isinstance(r, Mapping)] if isinstance(value, list) else []


def _first_line(text: object) -> str:
    if not isinstance(text, str):
        return ""
    return next((line.strip() for line in text.splitlines() if line.strip()), "")[:_LIMIT]


def _sources(binding: Mapping[str, Any]) -> list[str]:
    found: list[str] = []
    for key in ("from", "from_any", "collect"):
        value = binding.get(key)
        if isinstance(value, str):
            found.append(value)
        elif isinstance(value, list):
            found.extend(v for v in value if isinstance(v, str))
    return found


def _binding(binding: Mapping[str, Any], words: set[str]) -> dict[str, Any]:
    row: dict[str, Any] = {"name": binding.get("name")}
    for key in ("from", "from_any", "collect", "placement", "required", "query", "select"):
        if key in binding:
            row[key] = binding[key]
    if "collect" in binding:
        words.add("binding collect")
    if "from_any" in binding:
        words.add("binding from_any")
    source = binding.get("from")
    if isinstance(source, str):
        if source.startswith("inputs."):
            words.add("workflow input")
        elif source == "item" or source.startswith("item."):
            words.add("map item")
        elif source.startswith("carry."):
            words.add("loop carry")
        elif source.startswith("previous."):
            words.add("previous output")
        else:
            words.add("binding from")
    if binding.get("required") is False:
        words.add("optional binding")
    if isinstance(placement := binding.get("placement"), str):
        words.add(f"placement {placement}")
    return row


def _output(output: Mapping[str, Any], words: set[str]) -> dict[str, Any]:
    row = {
        k: output[k]
        for k in ("name", "form", "schema", "profile", "media_type", "max_bytes", "required")
        if k in output
    }
    if isinstance(form := output.get("form"), str):
        words.add(f"output {form}")
    if "schema" in output:
        words.add("output schema")
    if "profile" in output:
        words.add("contract profile")
    if facts := _rows(output.get("facts")):
        row["facts"] = [f.get("name") for f in facts]
        words.add("output facts")
    if checks := output.get("checks"):
        row["checks"] = checks
        words.add("output checks")
    return row


def _stage(
    stage: Mapping[str, Any], prefix: str, out: list[dict[str, Any]], words: set[str]
) -> None:
    key = stage.get("key")
    if not isinstance(key, str) or not key:
        return
    kind = str(stage.get("kind")) if isinstance(stage.get("kind"), str) else ""
    own: set[str] = {kind} if kind else set()
    address = f"{prefix}{key}"
    activation: dict[str, Any] = {}
    if after := stage.get("after"):
        activation["after"] = after
        own.add("after")
    if isinstance(join := stage.get("join"), str):
        activation["join"] = join
        own.add(f"join {join.split()[0]}")
    elif isinstance(join, Mapping):
        activation["join"] = dict(join)
        mode = next(iter(join), "")
        own.add(f"join {mode}")
    if "when" in stage:
        activation["when"] = stage["when"]
        own.add("when")
    if routes := _rows(stage.get("routes")):
        activation["routes"] = routes
        for route in routes:
            own.add(f"route {route.get('mode', 'exclusive')}")
            if "else" in route:
                own.add("route else")
    for field in ("on_fail", "on_reject"):
        if field in stage:
            activation[field] = stage[field]
            value = stage[field]
            mode = value if isinstance(value, str) else next(iter(value), "") if value else ""
            own.add(f"{field} {mode}" if field == "on_fail" else "on_reject")
    if "attempts" in stage:
        activation["attempts"] = stage["attempts"]
        own.add("attempts")
    inputs = [_binding(b, own) for b in _rows(stage.get("inputs"))]
    outputs = [_output(o, own) for o in _rows(stage.get("outputs"))]
    specific = {k: stage[k] for k in _SPECIFIC.get(kind, ()) if k in stage}
    environment = stage.get("environment")
    if isinstance(environment, Mapping):
        specific["environment"] = dict(environment)
        if "model" in environment:
            own.add("stage model")
        if "subagents" in environment:
            own.add("subagents")
    if "agent_profile" in stage:
        own.add("agent profile")
    if "harness_profile" in stage:
        own.add("harness profile")
    if kind == "operator":
        own.add("reduce with operator")
        if isinstance(op := stage.get("operator"), str):
            own.add("operator " + op.partition(":")[2].partition("@")[0])
    if kind == "checkpoint":
        own.add("signed review")
        if "packet" in stage:
            own.add("review packet")
    if kind == "call":
        own.add("call workflow")
    if kind == "map":
        own.update(
            f"map {f}"
            for f in ("complete_when", "max_concurrency", "tolerate_failures")
            if f in stage
        )
    if kind == "loop":
        own.update(f"loop {f}" for f in ("until", "carry", "on_exhausted") if f in stage)
    row: dict[str, Any] = {
        "key": key,
        "address": address,
        "kind": kind,
        "summary": _first_line(stage.get("instruction")) or _first_line(stage.get("title")),
        "outputs": [o.get("name") for o in outputs if isinstance(o.get("name"), str)],
        "activation": activation,
        "inputs": inputs,
        "contracts": outputs,
        "fields": specific,
    }
    out.append(row)
    body = _rows(stage.get("body"))
    for inner in body:
        _stage(inner, f"{address}/", out, words)
    row["patterns"] = sorted(own)
    if body:
        row["body"] = [s.get("key") for s in body if isinstance(s.get("key"), str)]
    words.update(own)


def _shape(stages: list[Mapping[str, Any]], words: set[str]) -> None:
    """Graph shape over the top-level stages: who reads or waits on whom."""
    keys = [s["key"] for s in stages if isinstance(s.get("key"), str)]
    if len(keys) == 1:
        words.add("single stage")
        return
    upstream: dict[str, set[str]] = {k: set() for k in keys}
    for stage in stages:
        key = stage.get("key")
        if key not in upstream:
            continue
        for binding in _rows(stage.get("inputs")):
            for source in _sources(binding):
                head = source.partition(".")[0]
                if head in upstream and head != key:
                    upstream[key].add(head)
        after = stage.get("after")
        for head in after if isinstance(after, list) else []:
            if head in upstream:
                upstream[key].add(head)
        if isinstance(stage.get("packet"), list):
            upstream[key].update(
                p.partition(".")[0]
                for p in stage["packet"]
                if isinstance(p, str) and p.partition(".")[0] in upstream
            )
        for route in _rows(stage.get("routes")):
            for branch in _rows(route.get("branches")):
                for target in branch.get("release") or []:
                    if target in upstream:
                        upstream[target].add(key)
            for target in route.get("else") or []:
                if target in upstream:
                    upstream[target].add(key)
    downstream: dict[str, set[str]] = {k: set() for k in keys}
    for key, heads in upstream.items():
        for head in heads:
            downstream[head].add(key)
    roots = [k for k in keys if not upstream[k]]
    if len(roots) > 1:
        words.add("parallel roots")
    fan_out = [k for k in keys if len(downstream[k]) > 1]
    fan_in = [k for k in keys if len(upstream[k]) > 1]
    if fan_out:
        words.add("fan-out")
    if fan_in:
        words.add("fan-in")
    if fan_out and fan_in:
        words.add("diamond")
    if not fan_out and not fan_in and len(roots) == 1:
        words.add("chain")


def outline(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """The workflow's patterns and its stages, nested ones addressed `outer/inner`."""
    workflow = manifest.get("workflow")
    workflow = workflow if isinstance(workflow, Mapping) else {}
    words: set[str] = set()
    stages: list[dict[str, Any]] = []
    top = _rows(workflow.get("stages"))
    for stage in top:
        _stage(stage, "", stages, words)
    _shape(top, words)
    for port in _rows(workflow.get("inputs")):
        if isinstance(port.get("from"), str) and port["from"].startswith("previous."):
            words.add("previous output")
    exports = _rows(workflow.get("exports"))
    if exports:
        words.add("export")
    if any(e.get("after") for e in exports):
        words.add("export after review")
    if workflow.get("workflow_profile"):
        words.add("workflow profile")
    if workflow.get("fail_fast"):
        words.add("fail_fast")
    profiles = {s.get("agent_profile") for s in _walk(top) if s.get("agent_profile")}
    models = {
        s["environment"].get("model")
        for s in _walk(top)
        if isinstance(s.get("environment"), Mapping) and s["environment"].get("model")
    }
    if len(profiles) + len(models) > 1:
        words.add("mixed models")
    environment = workflow.get("environment")
    if isinstance(environment, Mapping):
        capabilities = [c for c in environment.get("capabilities") or [] if isinstance(c, str)]
        if any(c.startswith("skill:") for c in capabilities):
            words.add("skills")
        if any(c.startswith("mcp_server:") for c in capabilities):
            words.add("mcp server")
    return {"patterns": sorted(words), "stages": stages}


def _walk(stages: list[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    found: list[Mapping[str, Any]] = []
    for stage in stages:
        found.append(stage)
        found.extend(_walk(_rows(stage.get("body"))))
    return found
