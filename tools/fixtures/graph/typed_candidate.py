"""Launch the K1 typed candidate witness through the catalog, author and person API profiles."""

import argparse
import base64
import hashlib
from pathlib import Path
from types import SimpleNamespace

import yaml
from tools.dev.runs import Client
from tools.fixtures.graph.graph_session import check, launch, save
from tools.fixtures.graph.provision_catalog_fixture import OPS, ROOT, Fixture, require

from mission_control.adapters.local.missionctl_profile import read_profile_file

FIXTURE = ROOT / "tests/acceptance/data/typed_candidate"


def export_revisions(owner_path, destination, run):
    owner = Client(read_profile_file(owner_path))
    try:
        for address in ("investigate", "missing_source"):
            lookup = {
                "run_id": run,
                "address": address,
                "attempt": 1,
                "output": "report",
                "revision": 1,
            }
            revision = owner.call("read_output_revision", lookup)["revision"]
            opened = owner.call("read_output_body", lookup)
            data = base64.b64decode(opened["data_base64"], validate=True)
            assert (
                revision["hash"] == opened["hash"] == "sha256:" + hashlib.sha256(data).hexdigest()
            )
            assert revision["size"] == len(data) and revision["acceptance_position"]
            assert (
                opened["revision_ref"] == revision["revision_id"] and opened["next_offset"] is None
            )
            save(
                destination / f"{address}-mc.json",
                {
                    "source": "read_output_revision",
                    "run": run,
                    "address": address,
                    "attempt": 1,
                    "revision": revision["revision_id"],
                    "acceptance_position": revision["acceptance_position"],
                    "stated": revision["stated"],
                    "hash": revision["hash"],
                    "body": data.decode(),
                    "revision_record": revision,
                    "opened": opened,
                },
            )
    finally:
        owner.http.close()


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--out", type=Path, required=True)
    args.add_argument("--export-run", help="Export the two accepted revisions of an existing run")
    args.add_argument(
        "--owner",
        type=Path,
        default=ROOT / "deployments/local/.generated/profile/.missionctl/belllabs-local.json",
    )
    opts = args.parse_args()
    if opts.export_run:
        export_revisions(opts.owner, opts.out, opts.export_run)
        return
    controls = SimpleNamespace(out=opts.out, owner=opts.owner, holds=None)
    f = Fixture(opts.owner, None, {}, "s1-ks-")
    docs = [
        (FIXTURE / filename).read_text(encoding="utf-8")
        for filename in ("model.yaml", "profile.yaml")
    ]
    refs = [yaml.safe_load(doc)["ref"] for doc in docs]
    families = [ref.rsplit("@", 1)[0] for ref in refs]
    publisher = f.mint("issuer", "publisher", "publisher", [], families)
    effective = {
        "model:typed-candidate",
        "contract_profile:typed-report",
        "provider:deep_agents",
        "transfer_profile:standard",
        "content_type:ai-engineer__evidence_report",
    }
    coordinator = f.mint("author", "agent", "author", OPS, sorted(effective))
    save(opts.out / "profiles.json", {"publisher": publisher, "author": coordinator})
    seed = [
        {
            ref: f.call("issuer", "put_item", {"document": doc})
            for ref, doc in zip(refs, docs, strict=True)
        }
        for _ in range(2)
    ]
    require(all(seed[0][ref]["hash"] == seed[1][ref]["hash"] for ref in refs), "typed seed differs")
    save(opts.out / "seed.json", seed)
    client = Client(read_profile_file(Path(coordinator["profile_file"])))
    try:
        checked, body = check(
            controls, client, "typed-candidate", (FIXTURE / "workflow.yaml").read_bytes()
        )
        launch(controls, client, "typed-candidate", checked, body)
    finally:
        client.http.close()


if __name__ == "__main__":
    main()
