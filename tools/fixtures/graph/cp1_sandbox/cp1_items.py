"""Catalog items and manifests of the Checkpoint 1 sandbox proof (spec 10 18.3, 18.7; FV-D262-264).

Everything here is data the runner submits through the public API. The components named by the
manifests (skills, MCP servers, vendor models, recipes) are Builder C's real seed, read from a
`seed-refs.json` resolved at run time; the runner adds only its scripted byte-oracle models and
the harness and agent profiles that join them.
"""

import json

import yaml

PREFIX = "cp1r"
DATA = json.dumps({"rows": [{"n": 1}, {"n": 2}, {"n": 3}, {"n": 4}]}, separators=(",", ":"))
GUIDE = "Runner guide: list the inputs, count the rows, write the report."
TOPIC = "CP1 sandbox proof"
INPUTS = {"data": DATA, "guide": GUIDE, "topic": TOPIC}
JQ = "jq -c '[.rows[].n] | add' \"$(find /inputs/data -type f | head -n 1)\""
LIST = "ls -R /inputs /skills"
IDENTITY = "id -u; pwd; env | sort"
REPORT_LOCKED = "# CP1 sandbox proof\n\nRows: 10.\n"
REPORT_NETWORKED = "# CP1 sandbox proof\n\nRows: 10.\nKeyed: 200.\n"
# Python probes: python3 is in every recipe image (spec 10 7.7's tool check); curl may not be.
KEYED = (
    'python3 -c "import json,urllib.request as u;'
    "r=u.Request('https://api.tavily.com/search',"
    "data=json.dumps({'query':'Mission Control sandbox exit','max_results':1}).encode(),"
    "headers={'Content-Type':'application/json'});"
    'print(u.urlopen(r,timeout=30).status)"'
)
UNGRANTED = (
    'python3 -c "import urllib.request as u;'
    "print(u.urlopen('https://example.com/',timeout=30).status)\""
)
PLAIN_GET = (
    'python3 -c "import urllib.request as u,urllib.error as e\n'
    "try:\n print(u.urlopen('https://api.tavily.com/',timeout=30).status)\n"
    'except e.HTTPError as x:\n print(x.code)"'
)
LOCKED_PROBE = (
    'python3 -c "import urllib.request as u;'
    "print(u.urlopen('https://api.tavily.com/',timeout=20).status)\""
)
USAGE = {"input_tokens": 10, "output_tokens": 10}


def call(name, **args):
    return {"tool_calls": [{"name": name, "args": args}], "usage": USAGE}


def execute(command):
    return call("execute", command=command)


def finish(report):
    return [
        call("write_file", file_path="/workspace/report.md", content=report),
        call(
            "submit_output",
            output="report",
            value="/workspace/report.md",
            stated={},
        ),
    ]


SCRIPTS = {
    # Each list is the order of execute calls the verifier reads back as shell entries.
    "locked": [LIST, JQ, LOCKED_PROBE, IDENTITY],
    "networked": [LIST, JQ, KEYED, UNGRANTED, IDENTITY],
    "langsmith": [LIST, JQ, PLAIN_GET, UNGRANTED, IDENTITY],
    "default": [LIST, JQ, IDENTITY],
}
REPORTS = {
    "locked": REPORT_LOCKED,
    "networked": REPORT_NETWORKED,
    "langsmith": REPORT_LOCKED,
    "default": REPORT_LOCKED,
}


def scripted_model(arm, stage):
    replies = [execute(c) for c in SCRIPTS[arm]] + finish(REPORTS[arm])
    return {
        "ref": f"model:{PREFIX}-{arm}@1",
        "body": {
            "kind": "scripted",
            "scripts": {stage: {"replies": replies, "when_exhausted": "stop"}},
        },
    }


def harness(name, settings, features=None):
    body = {"settings": {"provider": "provider:deep_agents@0.7.43", **settings}}
    if features:
        body["features"] = features
    return {"ref": f"harness_profile:{PREFIX}-{name}@1", "body": body}


def agent_profile(name, model, capabilities, hooks=None):
    settings = {"model": model, "capabilities": list(capabilities)}
    if hooks:
        settings["hooks"] = hooks
    return {"ref": f"agent_profile:{PREFIX}-{name}@1", "body": {"settings": settings}}


def capabilities(seed):
    skills = seed["skills"]
    servers = seed["mcp_servers"]
    return [
        skills["tavily"],
        skills["firecrawl"],
        skills["agent_browser"],
        servers["tavily"],
        servers["firecrawl"],
    ]


def items(seed):
    """The runner's own items: four scripted models, three harness profiles, the agent profiles."""
    recipe = seed["recipes"]["default"]
    caps = capabilities(seed)
    out = [scripted_model(arm, "proof") for arm in ("locked", "networked", "langsmith")]
    out.append(scripted_model("default", "plain"))
    out += [
        harness("docker", {"sandbox_provider": "docker", "recipe": recipe}),
        harness("langsmith", {"sandbox_provider": "langsmith", "recipe": recipe}),
        harness("plain", {}),
        harness("daytona", {"sandbox_provider": "daytona", "recipe": recipe}),
    ]
    out += [
        agent_profile(arm, f"model:{PREFIX}-{arm}@1", caps)
        for arm in ("locked", "networked", "langsmith")
    ]
    out.append(agent_profile("default", f"model:{PREFIX}-default@1", []))
    out.append(agent_profile("live", seed["models"]["openai"], caps))
    return out


def item_yaml(item):
    # JSON flow inside YAML, as 08's item files are written; the catalog's YAML reader refuses
    # some of PyYAML's block quoting of the scripted shell commands.
    return f"ref: {json.dumps(item['ref'])}\nbody: {json.dumps(item['body'], ensure_ascii=False)}\n"


def proof_stage(profile, harness_ref, sandbox, instruction=None):
    stage = {
        "key": "proof",
        "kind": "agent",
        "instruction": instruction
        or "List the inputs and skills, count the rows with jq, write and submit the report.",
        "agent_profile": profile,
        "harness_profile": harness_ref,
        "inputs": [
            {"name": "data", "from": "inputs.data", "placement": "file"},
            {"name": "guide", "from": "inputs.guide", "placement": "reference"},
            {"name": "topic", "from": "inputs.topic", "placement": "inline"},
        ],
        "outputs": [
            {"name": "report", "form": "file", "media_type": "text/markdown", "max_bytes": 65536}
        ],
    }
    if sandbox is not None:
        stage["environment"] = {"sandbox": sandbox}
    return stage


def workflow(key, stage, grants=None, extra_inputs=True):
    inputs = [
        {"name": "data", "form": "text", "max_bytes": 4096},
        {"name": "guide", "form": "text", "max_bytes": 4096},
        {"name": "topic", "form": "text", "max_bytes": 256},
    ]
    names = {b["name"] for b in stage.get("inputs", [])}
    doc = {
        "manifest_version": 1,
        "workflow": {
            "key": key,
            "transfer": {"profile": "transfer_profile:standard@1"},
            "inputs": [i for i in inputs if i["name"] in names] if extra_inputs else [],
            "stages": [stage],
        },
    }
    if grants is not None:
        doc["workflow"]["environment"] = {"sandbox": {"grants": grants}}
    return doc


def tavily_grant(seed):
    name = seed["secret_names"]["tavily"]
    return {
        "hosts": ["api.tavily.com"],
        "secrets": [{"secret": f"secret:{name}", "hosts": ["api.tavily.com"]}],
    }


def manifests(seed):
    """Every arm's manifest and the negative drafts, as YAML bytes, keyed by name."""
    hd = f"harness_profile:{PREFIX}-docker@1"
    hl = f"harness_profile:{PREFIX}-langsmith@1"
    out = {}
    out["docker-locked"] = workflow(
        f"{PREFIX}-locked",
        proof_stage(f"agent_profile:{PREFIX}-locked@1", hd, {"network": "locked", "size": "small"}),
    )
    networked_stage = proof_stage(
        f"agent_profile:{PREFIX}-networked@1", hd, {"network": "networked", "size": "small"}
    )
    out["docker-networked"] = workflow(f"{PREFIX}-networked", networked_stage, tavily_grant(seed))
    live = proof_stage(
        f"agent_profile:{PREFIX}-live@1",
        hd,
        {"network": "networked", "size": "small"},
        instruction=(
            "Goal: prove this sandbox. 1) List /inputs and /skills. 2) Run jq over the JSON file "
            "under /inputs/data to sum the field n of every row. 3) With python3 and urllib, POST "
            '{"query": "Mission Control sandbox exit", "max_results": 1} as JSON to '
            "https://api.tavily.com/search with no key of your own (the platform adds it "
            "outside the sandbox) and print the HTTP status. 4) Write /workspace/report.md "
            "stating the row sum "
            "and the status. 5) Submit /workspace/report.md as the output report."
        ),
    )
    out["docker-networked-live"] = workflow(f"{PREFIX}-live", live, tavily_grant(seed))
    out["langsmith-networked"] = workflow(
        f"{PREFIX}-langsmith",
        proof_stage(
            f"agent_profile:{PREFIX}-langsmith@1", hl, {"network": "networked", "size": "small"}
        ),
        {"hosts": ["api.tavily.com", "example.org"]},
    )
    plain = proof_stage(
        f"agent_profile:{PREFIX}-default@1", f"harness_profile:{PREFIX}-plain@1", None
    )
    plain["key"] = "plain"
    plain["inputs"] = [b for b in plain["inputs"] if b["name"] != "guide"]
    out["default-sandbox"] = workflow(f"{PREFIX}-default", plain)
    # Daytona (the installation's default provider since 2026-12-09): the locked proof stage on it.
    out["daytona-locked"] = workflow(
        f"{PREFIX}-daytona-locked",
        proof_stage(
            f"agent_profile:{PREFIX}-locked@1",
            f"harness_profile:{PREFIX}-daytona@1",
            {"network": "locked", "size": "small"},
        ),
    )
    out.update(negatives(seed, out["docker-networked"]))
    # X4, the unknown recipe, on the locked manifest (no grant to judge first): (a) the recipe's
    # carrier, a harness profile, names nothing; (b) a recipe named in the stage that the
    # installation does not hold (Builder B's named installation recipes).
    x4a = json.loads(json.dumps(out["docker-locked"]))
    x4a["workflow"]["stages"][0]["harness_profile"] = f"harness_profile:{PREFIX}-no-such-recipe@1"
    out["X4a-unknown-recipe-profile"] = x4a
    x4b = json.loads(json.dumps(out["docker-locked"]))
    x4b["workflow"]["stages"][0]["environment"]["sandbox"]["recipe"] = f"{PREFIX}-no-such-recipe"
    out["X4b-unknown-recipe-named"] = x4b
    return {name: yaml.safe_dump(doc, sort_keys=False).encode() for name, doc in out.items()}


def negatives(seed, base):
    """X1-X8 of expected.json: the networked proof manifest with one change each."""

    def copy():
        return json.loads(json.dumps(base))

    def grants(doc):
        return doc["workflow"]["environment"]["sandbox"]["grants"]

    def stage(doc):
        return doc["workflow"]["stages"][0]

    tavily = seed["secret_names"]["tavily"]
    out = {}
    d = copy()
    grants(d)["secrets"].append({"secret": f"secret:{PREFIX}_absent", "hosts": ["api.tavily.com"]})
    out["X1-ungranted-secret"] = d
    d = copy()
    grants(d)["hosts"].append("api.other.org")
    out["X2-host-beyond-ceiling"] = d
    d = copy()
    d["workflow"].pop("environment")
    stage(d)["harness_profile"] = f"harness_profile:{PREFIX}-langsmith@1"
    stage(d)["environment"]["sandbox"] = {"network": "locked", "size": "small"}
    out["X3-unqualified-cell"] = d
    d = copy()
    grants(d)["secrets"].append({"secret": f"secret:{PREFIX}_spare", "hosts": ["api.tavily.com"]})
    out["X5-archived-secret"] = d
    d = copy()
    grants(d)["hosts"].append("example.com")
    grants(d)["secrets"] = [{"secret": f"secret:{tavily}", "hosts": ["example.com"]}]
    out["X6-host-outside-secret"] = d
    d = copy()
    stage(d)["environment"]["sandbox"]["network"] = "locked"
    out["X7-locked-with-grants"] = d
    d = copy()
    stage(d)["harness_profile"] = f"harness_profile:{PREFIX}-langsmith@1"
    out["X8-keys-outside-langsmith"] = d
    return out


def research_manifest(seed, provider="docker"):
    """The owner's example (18.7, ST-97): one goal-directed worker stage on the research seed.

    On `docker` the sandbox reaches the Tavily and Firecrawl APIs with their keys added by the
    exit; on `daytona` (no `keys_outside`) it reaches only the pages it browses, and the Tavily and
    Firecrawl MCP servers, called by the work process with the stored keys, do the searching."""
    names = seed["secret_names"]
    research = seed["research"]
    settings = {
        "model": seed["models"]["openai"],
        "capabilities": [
            seed["skills"]["tavily"],
            seed["skills"]["firecrawl"],
            seed["skills"]["agent_browser"],
            seed["skills"]["report"],
            seed["mcp_servers"]["tavily"],
            seed["mcp_servers"]["firecrawl"],
        ],
    }
    if research.get("hooks"):
        settings["hooks"] = research["hooks"]
    profile = {"ref": f"agent_profile:{PREFIX}-research@1", "body": {"settings": settings}}
    if research.get("agent"):
        # The seed's own agent profile (Builder C): every Tavily skill, Firecrawl's core skills,
        # agent-browser, the report skill, both MCP servers and the report hook on its model.
        profile = {"ref": research["agent"], "body": None}
    stage = {
        "key": "research",
        "kind": "agent",
        "role": "worker",
        "instruction": research["instruction"],
        "agent_profile": profile["ref"],
        "harness_profile": research["harness"],
        "outputs": [
            {"name": "report", "form": "file", "media_type": "text/markdown", "max_bytes": 262144}
        ],
    }
    grants = {
        "hosts": ["api.tavily.com", "api.firecrawl.dev", *research.get("browse_hosts", [])],
        "secrets": [
            {"secret": f"secret:{names['tavily']}", "hosts": ["api.tavily.com"]},
            {"secret": f"secret:{names['firecrawl']}", "hosts": ["api.firecrawl.dev"]},
        ],
    }
    if provider == "daytona":
        grants = {"hosts": list(research.get("browse_hosts", []))}
    doc = {
        "manifest_version": 1,
        "workflow": {
            "key": f"{PREFIX}-research",
            "transfer": {"profile": "transfer_profile:standard@1"},
            "environment": {"sandbox": {"provider": provider, "grants": grants}},
            "stages": [stage],
        },
    }
    return profile, yaml.safe_dump(doc, sort_keys=False).encode()
