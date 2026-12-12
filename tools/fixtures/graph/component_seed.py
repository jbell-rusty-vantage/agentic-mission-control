"""The real component seed (FV-D264; the set John named on 2026-12-09): every Tavily skill and the
Tavily MCP server with its tools, Firecrawl's main skills (its 13 core skills and its four research
workflows), Vercel's agent-browser skill and Knowledge Services' own verification and research
skills, with vendor models, Deep Agents harness items and the two sandbox recipes, admitted
through the catalog. No Anthropic skills and no Firecrawl MCP server.

    vendor     copy each upstream skill folder, at its pinned commit, into the component seed
    check      judge every item body with the catalog's own validators, in this process
    provision  put every item as the owner through `catalog_put`, approve served MCP definitions,
               read each back admitted and runnable at its pinned hash, and retire replaced
               stand-ins and superseded versions

Run from the repository root with the root on the import path (tools/fixtures/graph/README.md).
"""

import argparse
import json
import re
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

from mission_control.domain.catalog.catalog_items import (
    ItemFile,
    ToolDefinition,
    read_item_file,
    with_definitions,
)
from mission_control.domain.catalog.item_bodies import validate_body

ROOT = Path(__file__).resolve().parents[3]
SEED = ROOT / "deployments/component-seed"
SKILLS = SEED / "skills"
ITEMS = SEED / "items"
PINS = SEED / "pins.json"
SERVED = SEED / "served"
SKILL_VERSION = "1"
NL = chr(10)

# One row for each upstream source: its repository, the commit every skill of it is pinned to,
# its licence and where its licence text is, and the folders whose every child holding a SKILL.md
# is one skill (or the exact skill folders, for a source we take one skill from).
SOURCES = {
    "tavily": {
        "repository": "https://github.com/tavily-ai/skills",
        "commit": "7805c202e844e1542d54a2458dbcec8e08245eef",
        "license": "MIT",
        "license_file": "LICENSE",
        "roots": ["skills/core", "skills/developers", "skills/tasks"],
    },
    "firecrawl": {
        "repository": "https://github.com/firecrawl/skills",
        "commit": "f23a7803fe4c7443b1434753063ee6e83be20165",
        "license": "ISC",
        "license_file": "LICENSE",
        # The main ones (2026-12-09): every core skill and the four research workflows.
        "skills": [
            *(
                f"skills/core/{name}"
                for name in (
                    "firecrawl",
                    "firecrawl-agent",
                    "firecrawl-alexandria",
                    "firecrawl-crawl",
                    "firecrawl-developer-index",
                    "firecrawl-download",
                    "firecrawl-interact",
                    "firecrawl-map",
                    "firecrawl-monitor",
                    "firecrawl-parse",
                    "firecrawl-research-index",
                    "firecrawl-scrape",
                    "firecrawl-search",
                )
            ),
            *(
                f"skills/workflows/{name}"
                for name in (
                    "firecrawl-deep-research",
                    "firecrawl-research-papers",
                    "firecrawl-knowledge-ingest",
                    "firecrawl-knowledge-base",
                )
            ),
        ],
    },
    "agent-browser": {
        "repository": "https://github.com/vercel-labs/agent-browser",
        "commit": "f0a98351ec920bd826b22c98dacf8414f04b9832",
        "tag": "v0.45.0",
        "license": "Apache-2.0",
        "license_file": "LICENSE",
        "skills": ["skills/agent-browser"],
    },
    # Our own (2026-12-09): Knowledge Services' verification and research skills, as they stand;
    # they will be updated later. No licence file: the owner's repository.
    "knowledge-services": {
        "repository": "https://github.com/jbell-rusty-vantage/agent-knowledge-services",
        "commit": "f0bed402d62c6ecb09fc8f6b5bcfcbc8ecf099c2",
        "license": "owner's (not for redistribution)",
        "license_file": None,
        "skills": ["skills/knowledge-verification", "skills/knowledge-research"],
    },
}

# What the recipes download, each pinned by version and by the digest its publisher gives.
RECIPE_PINS = {
    "image": "python:3.13-slim-bookworm (index digest, Docker Hub, 2026-12-08)",
    "node": "https://nodejs.org/dist/v26.14.0/node-v26.14.0-linux-x64.tar.xz sha256 "
    "9d71dc178e15eb59247e7acfc863b1ad501d0c8feffbec81ff775d43cfb0e8f1 (SHASUMS256.txt)",
    "uv": "uv==0.13.13 manylinux x86_64 wheel sha256 "
    "282acd989aab172885143c209d8ecf3b5cce1d38a8756f243567853039f26dde (PyPI)",
    "agent-browser": "npm agent-browser@0.45.0 integrity sha512-lzdtbRwTthLy/2FyxYBWpiI7rg6CGojoVj"
    "ym1UP59hWwdTYDGSO13XwzQiEvYaInvDstHmNC5UBW7rXp6vMXMA== (tag v0.45.0, Apache-2.0)",
    "chrome": "Chrome for Testing, last known good at build, installed by agent-browser install",
}

# The Deep Agents and LangChain components the pinned provider builds on every agent stage. They
# are the `provider:deep_agents@0.7.43` item's, not catalog items: spec 08, 7.7 keeps the provider
# features a closed list and 7.11 says what the adapter builds (FV-D263 makes the filesystem
# middleware and its tools run on a sandbox for every stage).
PROVIDER_COMPONENTS = {
    "packages": {"deepagents": "0.7.43", "langchain": "1.5.2", "mcp": "2.3.0"},
    "always_built": {
        "filesystem middleware and its tools (ls, read_file, write_file, edit_file, delete, "
        "glob, grep, execute on a sandbox)": (
            "deepagents.middleware.filesystem.FilesystemMiddleware"
        ),
        "sub-agent (task) middleware, when the stage has a roster": (
            "deepagents.middleware.subagents.SubAgentMiddleware"
        ),
        "summarization (compaction) middleware, the window keeper": (
            "deepagents.middleware.summarization._DeepAgentsSummarizationMiddleware"
        ),
        "skills middleware, reading /skills/": "deepagents.middleware.skills.SkillsMiddleware",
    },
    "provider_features": {
        "todo_list (planning, write_todos)": "langchain.agents.middleware.todo.TodoListMiddleware",
        "model_call_limit": "langchain.agents.middleware.ModelCallLimitMiddleware",
        "tool_call_limit": "langchain.agents.middleware.ToolCallLimitMiddleware",
    },
    "human_in_the_loop": "the kernel's tool approval, by a workflow profile's gated_tool_classes "
    "(08, 7.11); langchain's HumanInTheLoopMiddleware is not given (interrupt_on stays ungiven)",
    "mcp_tool_adapter": "adapters/providers/deep_agents/mcp_tools.py builds one langchain_core "
    "StructuredTool per pinned MCP tool (08, 7.11: the adapter imports no MCP library); "
    "langchain-mcp-adapters is not installed",
}

# Stand-ins the real seed replaces (FV-D264). They stay in the repository because byte-oracle
# carriers put them on their own stacks; `provision --retire-stand-ins` retires them on this one.
STAND_INS = {
    "skill:release-search@1": "skill:tavily-search@1",
    "skill:release-reading@1": "skill:firecrawl-scrape@1",
    "skill:release-browser@1": "skill:agent-browser@1",
}

# Earlier versions of seed items, replaced in this folder by the version named (items are immutable:
# a change is a new version). `provision` retires each that is still active.
SUPERSEDED = {
    # @1 asked for the internal-comms skill's format; the seed holds no such skill (2026-12-09).
    "instruction_part:deep-research@1": "instruction_part:deep-research@2",
    "agent_profile:deep-research@1": "agent_profile:deep-research@2",
    "agent_profile:deep-research-anthropic@1": "agent_profile:deep-research-anthropic@2",
}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def skill_folders(source: str, checkout: Path) -> Iterator[Path]:
    spec = SOURCES[source]
    for relative in spec.get("skills", []):
        yield checkout / relative
    for root in spec.get("roots", []):
        yield from sorted(p for p in (checkout / root).iterdir() if (p / "SKILL.md").is_file())


def skill_document(folder: Path) -> bytes:
    """The item file of one vendored skill: every file of its folder, by its path, as text."""
    files = {
        path.relative_to(folder).as_posix(): path.read_bytes().decode("utf-8")
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }
    ref = f"skill:{folder.name}@{SKILL_VERSION}"
    return json.dumps({"ref": ref, "body": {"files": files}}, ensure_ascii=False).encode()


def documents() -> list[tuple[str, bytes]]:
    """Every seed item file, the skills first: (path under the seed, the item file's bytes)."""
    out = [
        (f"skills/{source.name}/{folder.name}", skill_document(folder))
        for source in sorted(SKILLS.iterdir())
        if source.is_dir()
        for folder in sorted(source.iterdir())
        if folder.is_dir()
    ]
    out.extend(
        (path.relative_to(SEED).as_posix(), path.read_bytes())
        for path in sorted(ITEMS.glob("*/*.yaml"))
    )
    return out


def item_of(path: str, data: bytes) -> ItemFile:
    if path.startswith("items/"):
        return read_item_file(data, path=path.removeprefix("items/"))
    return read_item_file(data)


def served(file: ItemFile) -> ItemFile:
    """An MCP server's item with the definitions its server served at the recorded probe."""
    probe = json.loads((SERVED / f"{file.item}.json").read_bytes())
    require(probe["url"] == file.body["url"], f"{file.ref}: the probe read another address")
    return with_definitions(
        file,
        [ToolDefinition(t["name"], t["description"], t["input_schema"]) for t in probe["tools"]],
    )


SANDBOX_SETTINGS = (
    "sandbox_provider",
    "network",
    "recipe",
    "sandbox_size",
    "sandbox_env",
    "grants",
)
IMAGE = re.compile(r"^[a-z0-9][a-z0-9._/:-]{0,254}@sha256:[0-9a-f]{64}$")
ENV = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")


def sandbox_settings_shape(settings: dict) -> None:
    """Spec 10, 7.2's table for the settings a harness profile gives, judged here only while the
    catalog's own validator does not know them yet (they join `item_bodies` with MCB-29)."""
    recipe = settings["recipe"]
    require(set(recipe) <= {"image", "setup"} and IMAGE.match(recipe["image"]), "recipe image")
    setup = recipe.get("setup", [])
    require(len(setup) <= 32 and all(0 < len(c) <= 2000 for c in setup), "recipe setup")
    require(settings.get("network", "locked") in ("locked", "networked"), "network")
    env = settings.get("sandbox_env", {})
    require(
        len(env) <= 32
        and all(
            ENV.match(k) and not k.startswith("MC_") and len(v) <= 1000 for k, v in env.items()
        ),
        "sandbox_env",
    )


def validate(file: ItemFile) -> str:
    """Judge one item with the catalog's own validator; say how it was judged."""
    if file.kind == "mcp_server":
        file = served(file)
    settings = file.body.get("settings", {})
    sandbox = [k for k in SANDBOX_SETTINGS if k in settings]
    try:
        import mission_control.domain.sandbox.sandbox_fragments  # noqa: F401  (10, 7.2)
    except ImportError:
        if sandbox:
            sandbox_settings_shape(settings)
            rest = {k: v for k, v in settings.items() if k not in sandbox}
            body = {**file.body, "settings": rest}
            file = read_item_file(json.dumps({"ref": file.ref, "body": body}).encode())
            validate_body(file, production=True)
            return "catalog validator, and spec 10's table for " + ", ".join(sandbox)
    validate_body(file, production=True)
    return "catalog validator"


def check() -> dict[str, dict[str, str]]:
    pins = json.loads(PINS.read_bytes())
    seen = {}
    for path, data in documents():
        file = item_of(path, data)
        require(file.ref not in seen, f"{file.ref} is given twice")
        judged = validate(file)
        seen[file.ref] = {"path": path, "hash": file.hash, "judged": judged}
    pinned = {ref: row["item_hash"] for ref, row in pins["items"].items()}
    require(
        pinned == {ref: row["hash"] for ref, row in seen.items()},
        "pins.json differs from the seed's item hashes; run vendor again",
    )
    return seen


def vendor(checkouts: dict[str, Path]) -> None:
    rows: dict[str, dict] = {}
    for source, checkout in checkouts.items():
        spec = SOURCES[source]
        head = subprocess.run(
            ["git", "-C", str(checkout), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        require(head == spec["commit"], f"{source} is at {head}, not its pin {spec['commit']}")
        target = SKILLS / source
        if target.exists():
            shutil.rmtree(target)
        for folder in skill_folders(source, checkout):
            shutil.copytree(folder, target / folder.name)
            data = skill_document(target / folder.name)
            file = read_item_file(data)
            require(file.ref not in rows, f"{file.ref} comes from two sources")
            rows[file.ref] = {
                "kind": "skill",
                "source": source,
                "url": f"{spec['repository']}/tree/{spec['commit']}/"
                + folder.relative_to(checkout).as_posix(),
                "commit": spec["commit"],
                "license": spec["license"],
                "item_hash": file.hash,
            }
        if spec["license_file"]:
            shutil.copyfile(checkout / spec["license_file"], target / "LICENSE")
        else:
            (target / "LICENSE").write_text(
                f"{spec['license']}: {spec['repository']}{NL}", encoding="utf-8", newline=NL
            )
    pins = json.loads(PINS.read_bytes()) if PINS.exists() else {"items": {}}
    vendored = {
        f"skill:{folder.name}@{SKILL_VERSION}"
        for source in SKILLS.iterdir()
        if source.is_dir()
        for folder in source.iterdir()
        if folder.is_dir()
    }
    kept = {
        ref: row
        for ref, row in pins["items"].items()
        if row.get("kind") != "skill"
        or (row.get("source") not in checkouts and ref in vendored and row.get("source") in SOURCES)
    }
    kept = {ref: row for ref, row in kept.items() if row.get("kind") == "skill"}
    for path in sorted(ITEMS.glob("*/*.yaml")):
        file = read_item_file(path.read_bytes(), path=path.relative_to(ITEMS).as_posix())
        row = {"kind": file.kind, "item_hash": file.hash}
        if file.kind == "mcp_server":
            probe = json.loads((SERVED / f"{file.item}.json").read_bytes())
            row |= {
                "url": file.body["url"],
                "definitions_hash": probe["definitions_hash"],
                "tools": len(probe["tools"]),
                "secret": sorted(file.body.get("headers", {}).values()),
            }
        elif file.kind == "model":
            row |= {k: file.body[k] for k in ("vendor", "model", "key")}
        elif "recipe" in file.body.get("settings", {}):
            row |= {"recipe": file.body["settings"]["recipe"]["image"], "pins": RECIPE_PINS}
        kept[file.ref] = row
    pins["sources"] = SOURCES
    pins["provider_components"] = PROVIDER_COMPONENTS
    pins["items"] = dict(sorted({**kept, **rows}.items()))
    PINS.write_text(
        json.dumps(pins, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline=NL
    )
    # The licence file sits beside a source's skills; it is not one of any skill's files.
    for source in checkouts:
        require((SKILLS / source / "LICENSE").is_file(), f"{source} has no licence")


def probe() -> dict[str, str]:
    """List each seed MCP server's tools once through Mission Control's own MCP client, with the
    key its header names read from this process's environment (the secret's name, upper-cased),
    and record what was served. A tools/list spends no tool credit."""
    import asyncio
    import os
    from uuid import UUID

    from mission_control.adapters.mcp.mcp_server_client import McpServerClient
    from mission_control.domain.agents.remote_definitions import definitions_hash
    from mission_control.domain.catalog.item_bodies import server_address
    from mission_control.domain.surface.edge_types import TenantId

    def resolve(tenant, url, header, name):
        value = os.environ.get(name.upper())
        return "Bearer " + value if value and header.lower() == "authorization" else None

    client = McpServerClient(True, resolve)
    SERVED.mkdir(exist_ok=True)
    hashes = {}
    for path, data in documents():
        file = item_of(path, data)
        if file.kind != "mcp_server":
            continue
        url, headers = server_address(file)
        tools = asyncio.run(client.served(TenantId(UUID(int=1)), url, headers))
        record = {
            "url": url,
            "probed": "tools/list through McpServerClient",
            "definitions_hash": definitions_hash(tools),
            "tools": [
                {"name": t.name, "description": t.description, "input_schema": t.input_schema}
                for t in tools
            ],
        }
        (SERVED / f"{file.item}.json").write_text(
            json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        hashes[file.ref] = record["definitions_hash"]
    return hashes


def provision(owner_profile: Path, retire_stand_ins: bool) -> dict:
    from tools.fixtures.graph.provision_catalog_fixture import Fixture

    fixture = Fixture(owner_profile, None, {}, "")
    pins = json.loads(PINS.read_bytes())["items"]
    rows = []
    for path, data in documents():
        file = item_of(path, data)
        reply = fixture.call("owner", "catalog_put", {"document": data.decode("utf-8")})
        require(reply["hash"] == pins[file.ref]["item_hash"], f"{file.ref}: stored hash differs")
        shown = fixture.call("owner", "catalog_show", {"ref": file.ref})
        if file.kind == "mcp_server" and not shown["runnable"]:
            fixture.call("owner", "catalog_approve_tools", {"ref": file.ref})
            shown = fixture.call("owner", "catalog_show", {"ref": file.ref})
        require(
            shown["admitted"] and shown["runnable"] and shown["state"] == "active",
            f"{file.ref} is not active, admitted and runnable",
        )
        rows.append(
            {
                "ref": file.ref,
                "hash": reply["hash"],
                "created": reply["created"],
                "definitions_hash": shown.get("definitions_hash"),
            }
        )
    retired = []
    replaced = {**(STAND_INS if retire_stand_ins else {}), **SUPERSEDED}
    for old, real in sorted(replaced.items()):
        result = fixture.rpc(
            "owner", "tools/call", {"name": "catalog_show", "arguments": {"ref": old}}
        )
        found = None if result["isError"] else result["structuredContent"]["reply"]
        if found is not None and found["state"] == "active":
            fixture.call("owner", "catalog_retire", {"ref": old})
            retired.append({"ref": old, "replaced_by": real})
    return {"api": fixture.api, "items": rows, "retired": retired}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    vend = sub.add_parser("vendor")
    for source in SOURCES:
        vend.add_argument(f"--{source}", type=Path, help=f"a checkout of {source} at its pin")
    sub.add_parser("check")
    sub.add_parser("probe")
    prov = sub.add_parser("provision")
    prov.add_argument("--owner-profile", type=Path, required=True)
    prov.add_argument("--out", type=Path, required=True, help="a new receipt file")
    prov.add_argument("--retire-stand-ins", action="store_true")
    args = parser.parse_args()
    if args.command == "vendor":
        given = {s: getattr(args, s.replace("-", "_")) for s in SOURCES}
        vendor({s: p for s, p in given.items() if p is not None})
    elif args.command == "probe":
        print(json.dumps(probe(), indent=2))
    elif args.command == "check":
        seen = check()
        judged: dict[str, int] = {}
        for row in seen.values():
            judged[row["judged"]] = judged.get(row["judged"], 0) + 1
        print(json.dumps({"items": len(seen), "judged": judged}, indent=2))
    else:
        receipt = provision(args.owner_profile, args.retire_stand_ins)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8", newline=NL)
        print(json.dumps({"api": receipt["api"], "items": len(receipt["items"])}, indent=2))


if __name__ == "__main__":
    main()
