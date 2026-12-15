"""The real component seed, version SEED_VERSION (pins.json `seed`): the common agent skills and MCP
servers Mission Control's agents use, each pinned to an exact upstream commit or recorded probe, put
through the catalog API so that one command can always ingest it again.

Contents (3.2.0, John, 2026-12-14; earlier sets FV-D264 2026-12-08 and FV-D265 2026-12-09):
every Tavily skill and the Tavily MCP server; Firecrawl's 13 core skills, its four research
workflows and the Firecrawl MCP server; Vercel's agent-browser skill; every Knowledge Services skill
of its skill catalog, as `catalog_import source=knowledge_services` makes them; vendor models, the
Deep Agents harness items and the two sandbox recipes. Deep Agents and LangChain middlewares are the
pinned provider's own (PROVIDER_COMPONENTS), not catalog items.

    vendor         copy each upstream skill folder, at its pinned commit, into the component seed
    vendor-import  copy an import source's skill catalog (Knowledge Services) at its pinned commit
    check          judge every item body with the catalog's own validators, in this process
    probe          list each seed MCP server's tools once and record what it served (no tool call)
    provision      as a person (the owner's missionctl profile): put every item (an import item
                   through `catalog_import` when the installation's source offers the same bytes,
                   else `catalog_put` of the identical document), admit any item not yet admitted,
                   and read each back active, admitted and runnable at its pinned hash. Nothing is
                   retired unless `--retire-superseded` or `--retire-stand-ins` is given. An MCP
                   server is put with its recorded definitions, so a put never calls the server.

Run from the repository root with the root on the import path (tools/fixtures/graph/README.md);
docs/CATALOG-SEED.md says how to apply it to a stack.
"""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

from mission_control.adapters.local.import_sources import ConfiguredSource, read_skill_catalog
from mission_control.domain.catalog.catalog_items import (
    ItemFile,
    ToolDefinition,
    read_item_file,
    with_definitions,
)
from mission_control.domain.catalog.import_plan import plan_skills
from mission_control.domain.catalog.item_bodies import validate_body

ROOT = Path(__file__).resolve().parents[3]
SEED = ROOT / "deployments/component-seed"
SKILLS = SEED / "skills"
ITEMS = SEED / "items"
PINS = SEED / "pins.json"
SERVED = SEED / "served"
IMPORT = SEED / "import"
SKILL_VERSION = "1"
NL = chr(10)

# The seed's own version: a changed set of items is a new seed version (pins.json `seed`).
SEED_VERSION = "3.2.0"

# Import sources the seed holds a pinned copy of, in the format `catalog_import` reads
# (adapters/local/import_sources.py). Each skill becomes `skill:<id>@<version>` with
# `{files, source: {collection}}`, byte for byte what `catalog_import source=<name>` puts.
IMPORTS = {
    "knowledge_services": {
        "repository": "https://github.com/jbell-rusty-vantage/agent-knowledge-services",
        "commit": "05ce57027bc2c2e1bb62fe7e543ad119d495ab8f",
        "folder": "skills",
        "format": "knowledge-skill-catalog/v2",
        "collection": "knowledge-services",
        "license": "owner's (not for redistribution)",
        # What release the copy belongs to: the skill catalog's own contract and the database
        # contract package of the same commit (the KS repository has no single package version).
        "release": {
            "skill_catalog": "knowledge-skill-catalog/v2, contractVersion v1",
            "knowledge-db-contract": "2.6.0",
            "skills_last_changed": "8365f30da875c9156964e6190f5742f1b9138cbc (2026-12-13)",
        },
    },
}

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

# The seed's record in pins.json: its version, what each version changed, and what the catalog
# cannot hold as an item (so the seed names it here instead).
SEED_RECORD = {
    "name": "component-seed",
    "version": SEED_VERSION,
    "date": "2026-12-14",
    "apply": "tools/fixtures/graph/component_seed.py provision --owner-profile <owner profile> "
    "--out <new receipt> --authorized-by <who, when, where>",
    "history": [
        {
            "version": "1.0.0",
            "date": "2026-12-08",
            "commit": "51269a5b",
            "refs": "FV-D264",
            "change": "297 upstream skills, Tavily and Firecrawl MCP servers, models, recipes",
        },
        {
            "version": "2.0.0",
            "date": "2026-12-09",
            "commit": "5ea01798",
            "refs": "FV-D265",
            "change": "the set John named: Tavily, Firecrawl main skills, agent-browser, KS "
            "research and verification; Firecrawl MCP server and internal-comms dropped",
        },
        {
            "version": "2.1.0",
            "date": "2026-12-09",
            "commit": "89b2522c",
            "refs": "FV-D267",
            "change": "instruction_part and both deep-research profiles moved to @2",
        },
        {
            "version": "3.0.0",
            "date": "2026-12-14",
            "refs": "John, 2026-12-14",
            "change": "the Firecrawl MCP server again; every Knowledge Services skill as "
            "catalog_import makes it; a seed version; MCP servers put with their recorded "
            "definitions; provision admits and retires nothing unless asked",
        },
        {
            "version": "3.1.0",
            "date": "2026-12-14",
            "refs": "John, 2026-12-14 (Frontier Labs mission models)",
            "change": "models gpt-6-2-sol@1 (main agents), gpt-6-1-terra@1 (subagents) and "
            "claude-haiku-5-5@1",
        },
        {
            "version": "3.2.0",
            "date": "2026-12-14",
            "refs": "John, 2026-12-14 (GH-200: fix #200 now, no workaround)",
            "change": "agent_profile:terra-subagent@1, a roster subagent on gpt-6-1-terra@1",
        },
    ],
    "not_items": {
        "deep_agents middlewares and hooks": "the pinned provider's own features "
        "(provider:deep_agents@0.7.43; provider_components); a provider ships with a release "
        "(KIND_NOT_AUTHORED), a harness profile switches them on by `features`",
        "plugin": "KIND_NOT_AUTHORED not_built: no provider of this release has plugins",
        "stdio MCP servers (Playwright MCP, a local firecrawl-mcp)": "an mcp_server body is a "
        "remote `transport: http` URL called from the worker; a stdio command has no field",
        "Exa": "no exa_api_key in the env file or secrets map, and no recorded tools/list; its "
        "remote server can join as mcp_server:exa once both exist",
        "skill CLIs (firecrawl CLI, agent-browser web access)": "run in the sandbox; the research "
        "recipe installs agent-browser only, and a networked sandbox reaches only the hosts a "
        "workflow grants (grants.hosts), which no seed item grants",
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


def vendored_documents() -> list[tuple[str, bytes]]:
    """Every vendored skill's item file: (path under the seed, the item file's bytes)."""
    return [
        (f"skills/{source.name}/{folder.name}", skill_document(folder))
        for source in sorted(SKILLS.iterdir())
        if source.is_dir()
        for folder in sorted(source.iterdir())
        if folder.is_dir()
    ]


def import_documents(name: str) -> list[tuple[str, bytes]]:
    """An import source's items from the seed's pinned copy, planned by `catalog_import`'s own
    reader and planner: (path under the seed, the item document's bytes)."""
    spec = IMPORTS[name]
    folder = IMPORT / name
    offer = read_skill_catalog(ConfiguredSource(name, spec["format"], folder, spec["collection"]))
    out = []
    planned = plan_skills(offer.skills, offer.collection, True)
    for skill, plan in zip(offer.skills, planned, strict=True):
        require(plan.document is not None, f"{plan.ref}: {plan.code} {plan.reason}")
        out.append((f"import/{name}/{skill.id}", plan.document))
    return out


def documents() -> list[tuple[str, bytes]]:
    """Every seed item file: vendored skills, import items, then the authored items."""
    out = vendored_documents()
    for name in IMPORTS:
        out.extend(import_documents(name))
    out.extend(
        (path.relative_to(SEED).as_posix(), path.read_bytes())
        for path in sorted(ITEMS.glob("*/*.yaml"))
    )
    return out


def item_of(path: str, data: bytes) -> ItemFile:
    if path.startswith("items/"):
        return read_item_file(data, path=path.removeprefix("items/"))
    return read_item_file(data)


def put_document(path: str, data: bytes) -> bytes:
    """The document `provision` puts: an MCP server's carries the definitions its recorded probe
    served (`tool_definitions`), so the catalog pins them without calling the server."""
    file = item_of(path, data)
    if file.kind != "mcp_server":
        return data
    probe = json.loads((SERVED / f"{file.item}.json").read_bytes())
    require(probe["url"] == file.body["url"], f"{file.ref}: the probe read another address")
    document = {"ref": file.ref, "body": file.body, "tool_definitions": probe["tools"]}
    put = read_item_file(json.dumps(document, ensure_ascii=False).encode())
    require(put.hash == file.hash, f"{file.ref}: definitions changed the item hash")
    require(put.definitions_hash == probe["definitions_hash"], f"{file.ref}: definitions hash")
    return json.dumps(document, ensure_ascii=False).encode()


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
    require(pins.get("seed") == SEED_RECORD, "pins.json's seed record differs; run vendor again")
    require(pins.get("imports") == IMPORTS, "pins.json's imports differ; run vendor again")
    return seen


def import_rows() -> dict[str, dict]:
    """One pins.json row for each import item: its source, commit, collection and hash."""
    rows = {}
    for name, spec in IMPORTS.items():
        for path, data in import_documents(name):
            file = read_item_file(data)
            rows[file.ref] = {
                "kind": "skill",
                "import": name,
                "collection": spec["collection"],
                "url": f"{spec['repository']}/tree/{spec['commit']}/{spec['folder']}/"
                + path.rpartition("/")[2],
                "commit": spec["commit"],
                "license": spec["license"],
                "item_hash": file.hash,
            }
    return rows


def vendor_import(name: str, checkout: Path) -> None:
    """Copy an import source's skill catalog (its manifest and each skill folder it lists) from a
    checkout at its pin, with that folder clean, then write pins.json again."""
    spec = IMPORTS[name]
    git = ["git", "-C", str(checkout)]
    head = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True, check=True)
    require(head.stdout.strip() == spec["commit"], f"{name} is not at its pin {spec['commit']}")
    dirty = subprocess.run(
        [*git, "status", "--porcelain", "--", spec["folder"]],
        capture_output=True,
        text=True,
        check=True,
    )
    require(not dirty.stdout.strip(), f"{name}'s {spec['folder']} differs from its pin")
    source = checkout / spec["folder"]
    manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    target = IMPORT / name
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    shutil.copyfile(source / "manifest.json", target / "manifest.json")
    for entry in manifest["skills"]:
        shutil.copytree(source / entry["id"], target / entry["id"])
    vendor({})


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
    pins = {"seed": None, **(json.loads(PINS.read_bytes()) if PINS.exists() else {"items": {}})}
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
    pins["seed"] = SEED_RECORD
    pins["sources"] = SOURCES
    pins["imports"] = IMPORTS
    pins["provider_components"] = PROVIDER_COMPONENTS
    pins["items"] = dict(sorted({**kept, **rows, **import_rows()}.items()))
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


class Owner:
    """The catalog API as the person a missionctl profile names (kind owner): the profile's own
    server, `POST /v1/reads|acts/<operation>`, a request id derived from the seed version and the
    item so that a repeat lands on the same audit rows."""

    def __init__(self, profile: Path) -> None:
        import httpx

        document = json.loads(profile.read_bytes())
        require(document.get("kind", "owner") == "owner", f"{profile.name} is not an owner profile")
        self.api = document["server"].rstrip("/")
        self.client = httpx.Client(
            base_url=self.api,
            headers={"Authorization": "Bearer " + document["token"]},
            timeout=120,
            trust_env=False,
        )

    def call(self, mode: str, operation: str, arguments: dict, key: str = "") -> dict:
        """The reply, or SeedRefused with the refusals' codes and reasons."""
        request_id = f"seed-{SEED_VERSION}-{operation}-" + (
            hashlib.sha256(key.encode()).hexdigest()[:24] if key else uuid.uuid4().hex
        )
        response = self.client.post(
            f"/v1/{mode}/{operation}", json=arguments, headers={"MC-Request-Id": request_id}
        )
        body = response.json()
        if body.get("reply") is None:
            refusals = [(r.get("code"), r.get("reason")) for r in body.get("refusals", [])]
            raise SeedRefused(operation, response.status_code, refusals)
        return body["reply"]


class SeedRefused(RuntimeError):
    def __init__(self, operation: str, status: int, refusals: list) -> None:
        super().__init__(f"{operation} answered {status}: {refusals}")
        self.refusals = refusals


def import_route(owner: Owner, name: str, wanted: dict[str, str]) -> str:
    """`catalog_import` when the installation's source offers exactly the seed's bytes; otherwise
    `catalog_put` of the same documents (why is said in the receipt)."""
    try:
        dry = owner.call("acts", "catalog_import", {"source": name, "dry_run": True})
    except SeedRefused as error:
        return f"catalog_put (catalog_import refused: {error.refusals})"
    offered = {line["ref"]: line["hash"] for line in dry["lines"]}
    if any(offered.get(ref) != digest for ref, digest in wanted.items()):
        return "catalog_put (the installation's source offers other bytes than the seed's pin)"
    return "catalog_import"


def provision(
    owner_profile: Path,
    authorized_by: str,
    retire_stand_ins: bool = False,
    retire_superseded: bool = False,
) -> dict:
    owner = Owner(owner_profile)
    pins = json.loads(PINS.read_bytes())["items"]
    caller = owner.call("reads", "catalog_orient", {})["caller"]
    routes: dict[str, str] = {}
    imported: dict[str, bool] = {}
    for name in IMPORTS:
        items = [read_item_file(d) for _, d in import_documents(name)]
        wanted = {str(item.ref): str(item.hash) for item in items}
        route = import_route(owner, name, wanted)
        if route == "catalog_import":
            reply = owner.call(
                "acts",
                "catalog_import",
                {"source": name, "items": [ref[6:].partition("@")[0] for ref in wanted]},
                key=f"import:{name}:{IMPORTS[name]['commit']}",
            )
            refused = [line for line in reply["lines"] if line["outcome"] == "refused"]
            require(not refused, f"catalog_import refused {refused}")
            imported |= {line["ref"]: line["outcome"] == "put" for line in reply["lines"]}
        routes |= dict.fromkeys(wanted, route)
    rows = []
    for path, data in documents():
        file = item_of(path, data)
        route = routes.get(file.ref, "catalog_put")
        created = imported.get(file.ref)
        if not route.startswith("catalog_import"):
            document = put_document(path, data).decode("utf-8")
            reply = owner.call("acts", "catalog_put", {"document": document}, key=file.ref)
            require(
                reply["hash"] == pins[file.ref]["item_hash"], f"{file.ref}: stored hash differs"
            )
            created = reply["created"]
        shown = owner.call("reads", "catalog_show", {"ref": file.ref})
        admitted_now = False
        if not shown["admitted"]:
            owner.call("acts", "catalog_admit", {"ref": file.ref}, key="admit:" + file.ref)
            shown = owner.call("reads", "catalog_show", {"ref": file.ref})
            admitted_now = True
        require(shown["hash"] == pins[file.ref]["item_hash"], f"{file.ref}: catalog hash differs")
        require(
            shown["admitted"] and shown["runnable"] and shown["state"] == "active",
            f"{file.ref} is not active, admitted and runnable: {shown['state']}",
        )
        rows.append(
            {
                "ref": file.ref,
                "hash": shown["hash"],
                "route": route,
                "created": created,
                "admitted_now": admitted_now,
                "state": shown["state"],
                "admitted": shown["admitted"],
                "runnable": shown["runnable"],
                "definitions_hash": shown.get("definitions_hash"),
            }
        )
    retired = []
    replaced = {
        **(STAND_INS if retire_stand_ins else {}),
        **(SUPERSEDED if retire_superseded else {}),
    }
    for old, real in sorted(replaced.items()):
        try:
            found = owner.call("reads", "catalog_show", {"ref": old})
        except SeedRefused:
            continue
        if found["state"] == "active":
            owner.call("acts", "catalog_retire", {"ref": old}, key="retire:" + old)
            retired.append({"ref": old, "replaced_by": real})
    return {
        "seed": SEED_VERSION,
        "api": owner.api,
        "caller": caller,
        "authorized_by": authorized_by,
        "applied_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "items": rows,
        "retired": retired,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    vend = sub.add_parser("vendor")
    for source in SOURCES:
        vend.add_argument(f"--{source}", type=Path, help=f"a checkout of {source} at its pin")
    vend_import = sub.add_parser("vendor-import")
    for name in IMPORTS:
        vend_import.add_argument(f"--{name}", type=Path, help=f"a checkout of {name} at its pin")
    sub.add_parser("check")
    sub.add_parser("probe")
    prov = sub.add_parser("provision")
    prov.add_argument("--owner-profile", type=Path, required=True)
    prov.add_argument("--out", type=Path, required=True, help="a new receipt file")
    prov.add_argument(
        "--authorized-by", required=True, help="the person who authorized it, when and where"
    )
    prov.add_argument("--retire-stand-ins", action="store_true")
    prov.add_argument("--retire-superseded", action="store_true")
    args = parser.parse_args()
    if args.command == "vendor":
        given = {s: getattr(args, s.replace("-", "_")) for s in SOURCES}
        vendor({s: p for s, p in given.items() if p is not None})
    elif args.command == "vendor-import":
        for name in IMPORTS:
            if getattr(args, name) is not None:
                vendor_import(name, getattr(args, name))
    elif args.command == "probe":
        print(json.dumps(probe(), indent=2))
    elif args.command == "check":
        seen = check()
        judged: dict[str, int] = {}
        for row in seen.values():
            judged[row["judged"]] = judged.get(row["judged"], 0) + 1
        print(json.dumps({"seed": SEED_VERSION, "items": len(seen), "judged": judged}, indent=2))
    else:
        require(not args.out.exists(), f"{args.out} exists; name a new receipt file")
        check()
        receipt = provision(
            args.owner_profile, args.authorized_by, args.retire_stand_ins, args.retire_superseded
        )
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8", newline=NL)
        routes: dict[str, int] = {}
        for row in receipt["items"]:
            routes[row["route"]] = routes.get(row["route"], 0) + 1
        print(
            json.dumps(
                {
                    "seed": SEED_VERSION,
                    "api": receipt["api"],
                    "items": len(receipt["items"]),
                    "routes": routes,
                    "retired": len(receipt["retired"]),
                },
                indent=2,
            )
        )


if __name__ == "__main__":
    main()
