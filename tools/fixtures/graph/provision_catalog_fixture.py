"""Seed the disposable three-SDK catalog and prove the four coordinator grant projections."""

import argparse
import ipaddress
import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import yaml
from tools.dev.planes import read_env_file

ROOT = Path(__file__).resolve().parents[3]
SCOPES = {
    "primary": "research-source-one",
    "alternate": "research-source-two",
    "held": "research-indexed-three",
    "retriever": "research-retrieval",
}
OPS = [
    "catalog_orient",
    "catalog_find",
    "catalog_describe",
    "workflow_fit",
    "workflow_validate",
    "workflow_compose",
    "launch_submit",
]
ELIGIBLE = [
    "check:release-unique-sdks",
    "contract_profile:release-report",
    "transfer_profile:release-transfer",
    "harness_profile:release-worker",
    "harness_profile:bounded-tools",
    "hook:protect-releases",
    "instruction_part:source-evidence",
    "model:release-gateway",
    "schema:release-report",
    "schema:public-report-shape",
    "skill:conflict-report",
    "skill:release-reading",
    "skill:release-browser",
    "skill:release-search",
    "mcp_server:release-metrics",
    "workflow_profile:release-workflow",
    "provider:deep_agents",
    "schema:text",
    "schema:finding-row",
    "contract_profile:dataset",
    "contract_profile:file-bundle",
    "contract_profile:finding-rows",
    "contract_profile:report",
    "transfer_profile:standard",
]
EXTRA = {
    "primary": ["agent_profile:release-primary", "mcp_server:release-reader"],
    "alternate": ["agent_profile:release-alternate", "mcp_server:release-corrections"],
    "held": [
        "agent_profile:release-indexed",
        "mcp_server:release-corrections",
        "mcp_server:release-search",
    ],
}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def local_url(url):
    parsed = urlsplit(url)
    if (
        parsed.scheme != "http"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Expected a loopback HTTP fixture URL")
    if parsed.hostname != "localhost" and not ipaddress.ip_address(parsed.hostname).is_loopback:
        raise ValueError("Fixture endpoints must be loopback addresses")
    return url.rstrip("/")


class Fixture:
    def __init__(self, owner_profile, fixture, endpoints, prefix):
        self.owner = owner_profile.resolve()
        self.fixture = fixture
        self.prefix = prefix
        self.endpoints = endpoints
        self.env = read_env_file(ROOT / "deployments/local/.generated/local.env")
        self.api = local_url(self.env["MC_API_URL"])
        self.profiles = {"owner": self.owner}
        self.profile("owner", "owner")

    def profile(self, key, kind):
        doc = json.loads(self.profiles[key].read_bytes())
        require(
            doc.get("kind") == kind and doc.get("server", "").rstrip("/") == self.api,
            "Profile kind or API differs from this checkout's disposable installation",
        )
        return doc

    def mint(self, key, role, name, operations, families):
        home = self.owner.parent.parent
        require(
            self.owner.parent.name == ".missionctl",
            "Expected the disposable .missionctl owner profile",
        )
        args = [sys.executable, str(ROOT / "tools/dev/stack.py"), role, self.prefix + name]
        args.extend(arg for op in operations for arg in ("--operation", op))
        args.extend(arg for family in sorted(set(families)) for arg in ("--catalog-item", family))
        command = subprocess.run(
            args,
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            env={
                **os.environ,
                "USERPROFILE": str(home),
                "HOME": str(home),
                "DEV_LEDGER_DIR": str(home),
            },
        )
        require(command.returncode == 0, f"Installer refused {role} profile {name}")
        result = json.loads(command.stdout)
        self.profiles[key] = Path(result["file"])
        self.profile(key, role)
        return {
            "principal": result["principal"],
            "profile_file": result["file"],
            "operations": operations,
            "families": sorted(set(families)),
        }

    def rpc(self, key, method, params):
        token = json.loads(self.profiles[key].read_bytes())["token"]
        response = httpx.post(
            self.api + "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
            headers={"Authorization": "Bearer " + token},
            timeout=35,
            trust_env=False,
        )
        response.raise_for_status()
        return response.json()["result"]

    def call(self, key, name, fields=None, deny=False):
        result = self.rpc(key, "tools/call", {"name": name, "arguments": fields or {}})
        wire = result["structuredContent"]
        reasons = [(row["code"], row.get("reason")) for row in wire.get("refusals", [])]
        require(
            result["isError"] == deny,
            f"{key} {name}: unexpected disposition {reasons}",
        )
        return wire["refusals"] if deny else wire["reply"]

    def put(self, key, path):
        body = path.read_text(encoding="utf-8")
        parsed = yaml.safe_load(body)
        if parsed["ref"] in self.endpoints:
            field = "base_url" if parsed["ref"].startswith("model:") else "url"
            parsed["body"][field] = self.endpoints[parsed["ref"]]
            body = yaml.safe_dump(parsed, allow_unicode=True, sort_keys=False)
        return self.call(key, "catalog_put", {"document": body})

    def provision(self):
        require(
            (self.fixture / "sdk_gateway/access").is_dir(), "The SDK gateway fixture is missing"
        )
        profiles = {}
        profiles["private"] = self.mint(
            "private", "publisher", "fixture-private", [], ["schema:private-report-shape"]
        )
        profiles["proposal"] = self.mint(
            "proposal",
            "agent",
            "fixture-proposal",
            ["catalog_put", "catalog_show"],
            ["skill:proposed-release-reader"],
        )
        for key, name in SCOPES.items():
            ops = (
                OPS
                if key != "retriever"
                else ["catalog_orient", "catalog_find", "catalog_describe"]
            )
            profiles[key] = self.mint(
                key, "agent", name, ops, ELIGIBLE + EXTRA["held" if key == "retriever" else key]
            )
        return profiles

    def seed(self):
        paths = sorted((self.fixture / "sdk_research/items").glob("*/*.yaml")) + sorted(
            (self.fixture / "sdk_gateway/items").glob("*/*.yaml")
        )
        require(len(paths) == 24, "Expected the two complete admitted fixture item sets")
        access = self.fixture / "sdk_gateway/access"
        items = [("owner", p) for p in paths] + [("owner", access / "public-report-shape@1.yaml")]
        first = [self.put(key, p) for key, p in items]
        archive = "skill:release-archive@1"
        if self.call("owner", "catalog_show", {"ref": archive})["state"] != "revoked":
            self.call("owner", "catalog_revoke", {"ref": archive})
        hidden = [
            ("private", access / "private-report-shape@1.yaml"),
            ("proposal", access / "proposed-release-reader@1.yaml"),
        ]
        before = {key: self.call(key, "catalog_orient") for key in SCOPES}
        first.extend(self.put(key, p) for key, p in hidden)
        after = {key: self.call(key, "catalog_orient") for key in SCOPES}
        require(
            before == after,
            "Private publication or unadmitted proposal changed a caller's projection",
        )
        require(
            self.call("private", "catalog_show", {"ref": first[-2]["ref"]})["admitted"],
            "Private sibling was not admitted",
        )
        require(
            not self.call("proposal", "catalog_show", {"ref": first[-1]["ref"]})["admitted"],
            "Agent proposal was admitted",
        )
        generation = self.call("owner", "catalog_show", {"ref": archive})["generation"]
        repeat = [self.put(key, p) for key, p in items + hidden]
        for original, again in zip(first, repeat, strict=True):
            require(
                again["ref"] == original["ref"]
                and again["hash"] == original["hash"]
                and not again["created"],
                f"Repeated seed changed {original['ref']}",
            )
        require(
            self.call("owner", "catalog_show", {"ref": archive})["generation"] == generation,
            "Repeated seed advanced the catalog generation",
        )
        return {
            "first": first,
            "second": repeat,
            "generation_after_repeat": generation,
            "private_publication_preserved_projection": True,
        }

    def verify(self, profiles):
        receipts = {}
        for key in SCOPES:
            orient = self.call(key, "catalog_orient")
            require(
                orient["caller"] == profiles[key]["principal"],
                "Authenticated actor differs from minted principal",
            )
            stamp = orient["stamp"]
            inventory = sorted(tool["name"] for tool in self.rpc(key, "tools/list", {})["tools"])
            require(
                inventory == sorted(profiles[key]["operations"]),
                "Unexpected coordinator operation set",
            )
            visible = self.call(
                key,
                "catalog_find",
                {"query": "SDK release comparison", "kind": "schema", "stamp": stamp},
            )
            refs = [row["ref"] for row in visible["results"]]
            require(
                "schema:public-report-shape@1" in refs
                and "schema:private-report-shape@1" not in refs,
                "Search disclosed or omitted a same-title sibling",
            )
            route = "held" if key == "retriever" else key
            for family in sorted(
                {f for families in EXTRA.values() for f in families}
                | {"schema:private-report-shape", "skill:proposed-release-reader"}
            ):
                ref = family + "@1"
                granted = family in EXTRA[route]
                result = self.call(
                    key, "catalog_describe", {"ref": ref, "stamp": stamp}, deny=not granted
                )
                require(
                    result["component"]["ref"] == ref
                    if granted
                    else result[0]["code"] == "ITEM_NOT_FOUND",
                    f"Unexpected visibility for {key} {ref}",
                )
            models = self.call(key, "catalog_find", {"query": "", "kind": "model", "stamp": stamp})
            require(
                [m["ref"] for m in models["results"]] == ["model:release-gateway@1"],
                "Unexpected model inventory",
            )
            receipts[key] = {
                "caller": orient["caller"],
                "stamp": stamp,
                "operations": inventory,
                "counts": orient["counts"],
                "provider_table": orient["provider_table"],
                "visible_schema_refs": refs,
                "eligible_families": EXTRA[route],
            }
            if key != "retriever":
                manifest = (
                    self.fixture
                    / "sdk_gateway"
                    / {
                        "primary": "primary.yaml",
                        "alternate": "alternate.yaml",
                        "held": "held-out.yaml",
                    }[key]
                )
                fit = self.call(
                    key,
                    "workflow_fit",
                    {
                        "manifest": manifest.read_text(encoding="utf-8"),
                        "stage": "/workflow/stages/research",
                        "stamp": stamp,
                    },
                )
                require(
                    fit["stamp"] == stamp and any(row["outcome"] == "fits" for row in fit["lines"]),
                    "Fixture fit failed",
                )
                receipts[key]["fixture_fit"] = fit
        require(
            len({r["caller"] for r in receipts.values()}) == len(SCOPES),
            "Two grants share an actor",
        )
        return receipts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner-profile", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="New operator receipt directory")
    parser.add_argument(
        "--fixture-root", type=Path, default=ROOT / "tests/acceptance/data/08_agent_configuration"
    )
    parser.add_argument(
        "--name-prefix", default="", help="Optional prefix for all six fixture identities"
    )
    refs = {
        "reader": "mcp_server:release-reader@1",
        "corrections": "mcp_server:release-corrections@1",
        "metrics": "mcp_server:release-metrics@1",
        "search": "mcp_server:release-search@1",
        "gateway": "model:release-gateway@1",
    }
    for name in refs:
        parser.add_argument(
            f"--{name}-url", type=local_url, help="Override the fixture's local endpoint"
        )
    args = parser.parse_args()
    endpoints = {ref: url for name, ref in refs.items() if (url := getattr(args, name + "_url"))}
    fixture = Fixture(args.owner_profile, args.fixture_root, endpoints, args.name_prefix)
    args.out.mkdir(parents=True, exist_ok=False)

    def save(name, receipt):
        (args.out / name).write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")

    profiles = fixture.provision()
    save("scoped-profiles.json", profiles)
    save("seed.json", fixture.seed())
    save("scope-proof.json", fixture.verify(profiles))
    print(
        json.dumps(
            {
                "api": fixture.api,
                "receipts": str(args.out.resolve()),
                "caller_profiles": {key: profiles[key]["profile_file"] for key in SCOPES},
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
