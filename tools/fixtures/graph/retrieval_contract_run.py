"""One retrieval and contract run through the API (2026-12-09): what is searchable, exact and
full-text search, describe, then `workflow_validate` and `workflow_compose` (compile against the
catalog) of real manifests. Nothing is submitted or started.

    python -m tools.fixtures.graph.retrieval_contract_run --out <folder> [--profile P]

Writes `<folder>/NN-<step>.json` (each request and its reply) and `<folder>/summary.json`.
Run from the repository root with the root on the import path (tools/fixtures/graph/README.md).
"""

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any
from uuid import uuid4

from tools.dev.runs import Client, NotReady, open_client

ROOT = Path(__file__).resolve().parents[3]
SEED = ROOT / "deployments" / "workflow-seed" / "workflows"
CASES = ROOT / "tools" / "fixtures" / "graph" / "retrieval_cases"
NL = chr(10)


class Run:
    def __init__(self, client: Client, out: Path) -> None:
        self.client, self.out, self.n, self.summary = client, out, 0, []

    def post(
        self,
        family: str,
        name: str,
        fields: dict[str, Any],
        document: bytes | None = None,
        part: str = "manifest",
    ) -> dict[str, Any]:
        headers = {"MC-Request-Id": uuid4().hex}
        if document is None:
            response = self.client.http.post(f"/v1/{family}/{name}", json=fields, headers=headers)
        else:
            files = {
                part: ("manifest.yaml", document),
                "request": (None, json.dumps(fields), "application/json"),
            }
            response = self.client.http.post(f"/v1/{family}/{name}", files=files, headers=headers)
        envelope: dict[str, Any] = response.json()
        return envelope

    def step(
        self,
        label: str,
        family: str,
        name: str,
        fields: dict[str, Any],
        document: bytes | None = None,
        source: str | None = None,
    ) -> dict[str, Any]:
        self.n += 1
        envelope = self.post(family, name, fields, document)
        record = {
            "step": label,
            "operation": name,
            "request": fields,
            "manifest": source,
            "envelope": envelope,
        }
        # Only portable characters: on Windows a ":" in a name writes the content to an NTFS
        # stream git never sees (run 2 lost steps 19-21 that way).
        slug = re.sub(r"[^a-z0-9@._-]+", "-", label.lower()).strip("-")[:60]
        path = self.out / f"{self.n:02d}-{slug}.json"
        path.write_text(
            json.dumps(record, indent=1, ensure_ascii=False) + NL, encoding="utf-8", newline=NL
        )
        self.summary.append(
            {"n": self.n, "step": label, "file": path.name, **_digest(name, envelope)}
        )
        return envelope


def _digest(name: str, envelope: dict[str, Any]) -> dict[str, Any]:
    reply = envelope.get("reply")
    if reply is None:
        return {"refused": [r.get("code") for r in envelope.get("refusals") or []]}
    if name == "catalog_orient":
        return {
            "rows": sum(c["count"] for c in reply["counts"]),
            "kinds": {c["kind"]: c["count"] for c in reply["counts"]},
        }
    if name == "catalog_find":
        return {
            "total": reply["total"],
            "top": [f"{m['basis']}: {m['ref']}" for m in reply["results"][:5]],
        }
    if name == "catalog_describe":
        return {
            "ref": reply["component"]["ref"],
            "body_chars": len(reply["body"]),
            "children": reply["children_total"],
        }
    if name == "workflow_validate":
        return {
            "refusals": [f"{r['code']} @ {r['where']}" for r in reply["refusals"]],
            "located": len(reply.get("locations", [])),
        }
    if name == "workflow_compose":
        check = reply.get("check") or {}
        refusals = [
            f"{r['code']} line {r.get('line')} @ {r['where']}" for r in check.get("refusals", [])
        ]
        refusals += [f"{r['code']} @ {r['where']}" for r in reply["validate"]["refusals"]]
        return {
            "outcome": reply["outcome"],
            "launched": reply["launched"],
            "refusals": refusals,
            "lock": (check.get("lock") or {}).get("hash"),
            "lock_entries": (check.get("counts") or {}).get("lock_entries"),
            "next": reply["next"],
        }
    return {}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--profile")
    args = parser.parse_args()
    try:
        client = open_client(args.profile)
    except NotReady as error:
        print(str(error), file=sys.stderr)
        return 3
    args.out.mkdir(parents=True, exist_ok=True)
    run = Run(client, args.out)

    oriented = run.step("orient", "reads", "catalog_orient", {})
    stamp = oriented["reply"]["stamp"]
    finds = [
        ("exact ref skill", {"query": "skill:firecrawl-crawl@1"}),
        ("exact ref workflow", {"query": "workflow:triage-route@2"}),
        ("exact title agent profile", {"query": "deep-research", "kinds": ["agent_profile"]}),
        ("exact title operator", {"query": "count_support", "kinds": ["operator"]}),
        ("full text tools crawl a site", {"query": "crawl a site", "families": ["tool"]}),
        ("inside a word site", {"query": "site", "families": ["tool"]}),
        (
            "full text skills verify claims",
            {"query": "verify claims citations", "kinds": ["skill"], "limit": 5},
        ),
        ("server filter extract", {"query": "extract", "mcp_server": "mcp_server:tavily@2"}),
        (
            "provider filter subagent",
            {"query": "subagent", "provider": "provider:deep_agents@0.7.43", "limit": 5},
        ),
        ("workflow pattern join all", {"query": "join all", "families": ["workflow"]}),
        ("workflow pattern loop until", {"query": "loop until carry", "families": ["workflow"]}),
        ("stage pattern map item", {"query": "map item tolerate_failures", "kinds": ["stage"]}),
        ("stage pattern route", {"query": "route exclusive", "kinds": ["stage"]}),
        ("stage pattern placement file", {"query": "placement file", "kinds": ["stage"]}),
        ("example search", {"query": "battery", "families": ["example"]}),
        ("miss", {"query": "zzqx nonexistentword"}),
        ("stop words only", {"query": "the and of"}),
    ]
    for label, fields in finds:
        run.step(f"find {label}", "reads", "catalog_find", fields)
    for ref in (
        "workflow:question-map@2",
        "workflow:question-map@2#stage/investigate",
        "operator:count_support@1",
    ):
        run.step(f"describe {ref}", "reads", "catalog_describe", {"ref": ref, "stamp": stamp})

    manifests = [
        ("deep research fixture", CASES / "deep-research.manifest.yml"),
        ("broken on purpose", CASES / "broken.manifest.yml"),
        ("missing callee", CASES / "missing-callee.manifest.yml"),
        ("operator field type", CASES / "bad-count-support.manifest.yml"),
        *((f"seed {p.stem}", p) for p in sorted(SEED.glob("*.yml"))),
    ]
    for label, path in manifests:
        data = path.read_bytes()
        source = path.relative_to(ROOT).as_posix()
        run.step(f"validate {label}", "reads", "workflow_validate", {}, data, source)
        run.step(f"compose {label}", "acts", "workflow_compose", {}, data, source)

    (args.out / "summary.json").write_text(
        json.dumps(
            {"api": client.profile.server, "steps": run.summary}, indent=1, ensure_ascii=False
        )
        + NL,
        encoding="utf-8",
        newline=NL,
    )
    print(json.dumps({"steps": len(run.summary), "out": str(args.out)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
