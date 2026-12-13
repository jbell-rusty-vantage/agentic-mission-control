"""Reopen each scoped carrier's journal and attest the recorded activation and delivery."""

import argparse
import asyncio
import hashlib
import json
from pathlib import Path
from uuid import UUID

import yaml
from tests.acceptance.test_01_architecture import read_env

from mission_control.adapters.postgres.scope import AsyncpgLoginPool, Scope
from mission_control.adapters.postgres.wrappers.reads import run_journal_rows
from mission_control.domain.surface.edge_types import TenantId


def load(path):
    return json.loads(path.read_bytes())


def save(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def score(path):
    doc = load(path)
    arm = doc["arm"]
    folder = path.parent
    result = {"arm": arm, "run": doc.get("run"), "evidence": str(folder), "checks": {}, "gaps": []}
    checks = result["checks"]
    gaps = result["gaps"]
    if doc["status"] != "observed":
        refusals = doc.get("first_divergence")
        result["first_divergence"] = refusals
        expected = {
            "place-inline-oversize": ("PLACEMENT_NOT_ALLOWED", "does_not_fit"),
            "input-required-absent": ("INPUTS_INVALID", "missing"),
            "input-null-nonnullable": ("INPUTS_INVALID", "schema"),
            "input-utf8-oversize": ("INPUTS_INVALID", "too_large"),
        }.get(arm)
        checks["expected refusal before start"] = bool(
            expected
            and isinstance(refusals, list)
            and any((r["code"], r["reason"]) == expected for r in refusals)
            and not doc.get("run")
        )
        return result
    journal, transfers, barriers = (
        load(folder / name) for name in ("journal.json", "transfers.json", "barriers.json")
    )
    units = {u["address"]: u for u in load(folder / "units.json")}
    status = doc["dispositions"]
    execution = load(folder / "execution/receipt.json")
    result.update(
        commit=execution["commit"],
        provider=doc["provider"],
        usage=execution["usage"],
        provider_cost_usd=execution["provider_cost_usd"],
        manifest_hash=doc["manifest_hash"],
        lock_hash=doc["lock_hash"],
    )
    receipts = execution["outputs"]
    checks["all exported output bytes match recording"] = all(
        r["matches"]
        and r["recorded_hash"]
        == "sha256:" + hashlib.sha256((folder / "execution" / r["file"]).read_bytes()).hexdigest()
        for r in receipts
    )
    checks["journal positions unique and increasing"] = [r["position"] for r in journal] == sorted(
        {r["position"] for r in journal}
    )
    ready = {
        r["body"]["address"]: r["body"]["ids"].get("activation")
        for r in journal
        if r["kind"] == "event" and r["body"]["type"] == "stage.ready"
    }
    for who in units:
        admitted = [
            r
            for r in journal
            if r["kind"] == "event"
            and r["body"]["type"] == "stage.admitted"
            and r["body"]["address"] == who
        ]
        checks[f"{who} admission count equals its attempt"] = len(admitted) == units[who]["attempt"]

    def content(unit, kind):
        return [r for r in transfers if r["address"].startswith(unit + "/") and r["kind"] == kind]

    def opening(unit):
        return "\n".join(r["content"] for r in content(unit, "message"))

    def items(unit):
        return [
            d
            for row in content(unit, "plan_delivered")
            if (d := json.loads(row["content"]).get("item"))
        ]

    def sources(unit):
        return [d["source"] for d in items(unit)]

    def snapshot(key, unit):
        return next((u for u in barriers.get(key, {}).get("units", []) if u["address"] == unit), {})

    if arm == "join-settled-person":
        checks["c has durable person hold"] = (
            units["c"]["held"] and units["c"]["wait_reason"] == "person"
        )
        checks["collector remains blocked even after other producers accept"] = (
            units["collector"]["attempt"] == 0
            and status["collector"] == "blocked"
            and status["a"] == status["b"] == "accepted"
        )
        checks["versioned request visible to nominated person"] = (
            folder / "person-hold.json"
        ).is_file()
    elif arm.startswith("join-"):
        if arm.endswith("impossible"):
            checks["impossible join never starts"] = (
                units["collector"]["attempt"] == 0 and status["collector"] == "cancelled"
            )
            checks["terminal producer failures"] = status["c"] == "failed" and (
                arm.startswith("join-group") or status["b"] == "failed"
            )
        else:
            witness = ready["collector"]
            classes = {p["address"]: p["class"] for p in witness["predecessors"]}
            states = {
                "join-all": ("accepted", "accepted", "accepted"),
                "join-any": ("open", "accepted", "open"),
                "join-first": ("accepted", "open", "open"),
                "join-settled": ("accepted", "accepted", "closed"),
                "join-quorum-keep": ("accepted", "accepted", "open"),
                "join-quorum-retire": ("accepted", "open", "accepted"),
                "join-group": ("accepted", "accepted", "accepted"),
            }
            checks["release classifications match all and only named members"] = classes == dict(
                zip("abc", states[arm], strict=True)
            )
            checks["collector accepted exact selected source(s)"] = status[
                "collector"
            ] == "accepted" and sources("collector") == (
                ["a", "b"] if arm == "join-settled" else ["b"] if arm == "join-any" else ["a"]
            )
            checks["retired subscription set"] = witness["retired"] == {
                "join-first": ["b", "c"],
                "join-quorum-retire": ["b"],
            }.get(arm, [])
            if arm in ("join-first", "join-quorum-retire"):
                checks["second consumer receives shared losing b revision"] = (
                    sources("second_consumer") == ["b"] and status["second_consumer"] == "accepted"
                )
            if arm in ("join-all", "join-group", "join-settled"):
                checks["collector blocked at A+B barrier"] = (
                    snapshot("c", "collector").get("status") == "blocked"
                )
            if arm == "join-group":
                checks["subject coverage B-1 B-1 B-2"] = [
                    p["serves"] for p in witness["predecessors"]
                ] == [["B-1"], ["B-1"], ["B-2"]]
            if arm == "join-settled":
                checks["failed member retained in collection"] = "c.out (failed)" in opening(
                    "collector"
                )
                if (folder / "person-hold.json").is_file():
                    hold = load(folder / "person-hold.json")
                    checks["reviewer closed the same held attempt before release"] = (
                        snapshot("person", "c").get("held")
                        and snapshot("person", "collector").get("attempt") == 0
                        and hold["presented"]["attempt"] == units["c"]["attempt"] == 1
                        and hold["answer"]["answer_ref"] == hold["reopened"]["answer_ref"]
                        and any(
                            row["position"] > hold["answer"]["position"]
                            and row["body"].get("type") == "stage.ready"
                            and row["body"]["address"] == "collector"
                            for row in journal
                        )
                    )
                else:
                    gaps.append(
                        "The provider paused while c was running. The governed final failure of "
                        "a person-held attempt remains unproved."
                    )
            if arm == "join-quorum-keep":
                checks["b first, then a, c remains runnable"] = (
                    snapshot("a", "b").get("status") == "accepted" and status["c"] == "accepted"
                )
    elif arm.startswith("route-"):
        taken = (
            ["fallback"]
            if arm.endswith("fallback")
            else ["a", "b"]
            if arm.startswith("route-multi")
            else ["a"]
        )
        checks["selected branches match route mode"] = [
            u for u in ("a", "b", "fallback") if status[u] == "accepted"
        ] == taken
        checks["collection includes only selected bytes"] = sources("read") == taken
        checks["all member dispositions in declaration order"] = [
            line.split()[2]
            for line in opening("read").splitlines()
            if line.startswith("Member reports:")
        ] == ["a.out", "b.out", "fallback.out"]
    elif arm.startswith(("on_fail", "on_reject")):
        checks["ordinary reader cannot consume a failed or rejected head"] = units["read"][
            "attempt"
        ] == 0 and not items("read")
        if arm.endswith("hold"):
            checks["person wait leaves reader pending"] = (
                units["produce"]["wait_reason"] == "person" and status["read"] == "blocked"
            )
            if (folder / "person-hold.json").is_file():
                hold = load(folder / "person-hold.json")
                checks["assigned request opens and invalid version or attempt is refused"] = (
                    hold["presented"]["state"] == "pending"
                    and hold["wrong_version"].get("code") == "ACT_INVALID"
                    and hold["wrong_attempt"].get("code") == "TARGET_UNAVAILABLE"
                )
            else:
                gaps.append("The unit records a person wait. Its versioned task was not reopened.")
        else:
            checks["final producer disposition and closed reader"] = (
                status["produce"] == ("failed" if arm.startswith("on_fail") else "rejected")
                and status["read"] == "cancelled"
            )
            if arm.endswith("route"):
                checks["triage accepted"] = status["triage"] == "accepted"
    elif arm.startswith("place-"):
        mode = arm.split("-")[1]
        selected = items("read")
        digest = "sha256:" + hashlib.sha256(b"70").hexdigest()
        checks["only investigate supplies the selected scalar"] = (
            len(selected) == 1
            and sources("read") == ["investigate"]
            and (
                selected[0]["select"],
                selected[0]["placement"],
                selected[0]["size"],
                selected[0]["hash"],
            )
            == ("/score", mode, 2, digest)
        )
        checks["audit only gates"] = [p["address"] for p in ready["read"]["predecessors"]] == [
            "audit",
            "investigate",
        ]
        checks["exact worker result"] = any(
            r["stage"] == "read" and (folder / "execution" / r["file"]).read_bytes() == b"70"
            for r in receipts
        )
        checks["actual first input or opened tool"] = (
            opening("read") == "Input score:\n70"
            if mode == "inline"
            else any(
                row["facts"]["hash"] == digest
                and row["facts"]["revision_id"] == selected[0]["revision_id"]
                for row in content("read", "input_opened")
            )
        )
    elif arm.startswith("binding-") or arm == "optional-present":
        if arm == "binding-required":
            checks["absent required input skips reader"] = (
                status["read"] == "skipped" and units["read"]["attempt"] == 0
            )
        else:
            expected = {
                "binding-optional": [],
                "binding-collect": ["a"],
                "binding-from-any": ["a"],
                "optional-present": ["b"],
            }[arm]
            checks["reader receives only eligible bound sources"] = (
                sources("read") == expected and status["read"] == "accepted"
            )
            if arm == "binding-collect":
                checks["b skipped before accepted a in first input"] = opening("read").startswith(
                    "Member reports: b.out (skipped)\n\nMember reports: a.out (accepted)"
                )
    elif arm.startswith("input-"):
        expected = {
            "input-present-empty": "Input probe:\n",
            "input-present-null": "Input probe:\nnull",
            "input-optional-absent": "No inputs.",
        }[arm]
        checks["missing empty and null distinguishable at reader"] = opening("read") == expected
    elif arm.startswith("predicate-"):
        checks["observed condition disposition and skip reason"] = (
            status["read"],
            units["read"]["reason"],
        ) == {
            "predicate-true": ("accepted", None),
            "predicate-false": ("skipped", "when_false"),
            "predicate-unknown": ("skipped", "when_unknown"),
        }[arm]
    elif arm == "diamond":
        checks["fork pins same upstream revision"] = (
            items("left")[0]["revision_id"] == items("right")[0]["revision_id"]
        )
        checks["merge receives two distinct accepted revisions"] = (
            sources("merge") == ["left", "right"]
            and len({s["revision_id"] for s in items("merge")}) == 2
        )
    elif arm.startswith("fail-fast"):
        checks["final independent result depends on fail_fast"] = status[
            "bad"
        ] == "failed" and status["independent"] == (
            "accepted" if arm.endswith("off") else "cancelled"
        )
    elif arm == "all-branches-skipped":
        checks["collector skipped before admission"] = (
            status["c"] == "accepted"
            and units["collector"]["reason"] == "input_skipped"
            and units["collector"]["attempt"] == 0
        )
    elif arm == "sdk-landscape":
        checks["deep route merges then audits"] = [
            status[k] for k in ("plan", "scan_deep", "merge", "audit", "scan_quick", "triage")
        ] == ["accepted"] * 4 + ["skipped"] * 2
        checks["audit file matches evidence"] = any(
            r["stage"] == "audit" and r["name"] == "findings" for r in receipts
        )
    elif arm == "03-sdk-scan-baseline":
        checks["normal canned scan then summary"] = status == {
            "scan": "accepted",
            "summarize": "accepted",
        } and sources("summarize") == ["scan"]
    elif arm == "notes-trace-answers":
        checks["standard outputs available to reviewer"] = {
            r["output"] for r in items("review")
        } == {"notes", "trace", "answers"}
        if not checks["standard outputs available to reviewer"]:
            gaps.append(
                "Review received no standard outputs. The accepted revisions and separate "
                "receiver and analyst grants remain unproved."
            )
    if arm == "notes-trace-answers":
        comparison = folder.parents[2] / "coverage-standard-outputs.json"
        if comparison.is_file():
            independent = load(comparison)
            archive = independent["archive"]
            receiver = independent["receiver"]
            ids = {s["scoped_revision"]["revision_id"] for s in archive.values()}
            hashes = {p["hash"] for p in receiver["returned_content"]}
            checks.clear()
            gaps.clear()
            checks["all standard revisions independently reopened and distinct"] = (
                set(archive) == {"notes", "trace", "answers"}
                and len(ids) == 3
                and all(s["hash"] == s["scoped_revision"]["hash"] for s in archive.values())
            )
            checks["receiver used granted notes and trace and cited signed answer"] = {
                archive["notes"]["hash"],
                archive["trace"]["hash"],
            } <= hashes and independent["authenticated_answer"]["receipt"][
                "answer_ref"
            ] in receiver["answer"]
            checks["accepted finished run"] = (
                independent["receipt"]["accepted"] and independent["finished_state"] == "ended"
            )
            positive = folder.parents[1] / independent["run"]
            actual = load(positive / "execution/receipt.json")
            installed = load(positive.parent / "installed-check.json")["reply"]
            result.update(
                run=independent["run"],
                evidence=str(positive),
                verification=str(comparison),
                supersedes=doc["run"],
                commit=actual["commit"],
                usage=actual["usage"],
                provider_cost_usd=actual["provider_cost_usd"],
                manifest_hash=installed["manifest_hash"],
                lock_hash=installed["lock"]["hash"],
            )
    return result


async def journals(out):
    env = read_env()
    installed = await asyncio.to_thread(Path(env["MC_INSTALLATION_FILE"]).read_bytes)
    tenant = yaml.safe_load(installed)["tenant"]
    scope = Scope(TenantId(UUID(tenant["id"])), tenant["application"])
    pool = AsyncpgLoginPool("mc_api", env["MC_DATABASE_URL_API"])
    observations = {}
    for path in sorted(out.glob("*/*/*/observation.json"), key=lambda p: p.stat().st_mtime):
        doc = load(path)
        observations[doc["arm"]] = path
    try:
        for path in observations.values():
            doc = load(path)
            if doc["status"] != "observed":
                continue
            records = await run_journal_rows(pool, scope, UUID(doc["run"]))
            rows = [
                {
                    "position": r.position,
                    "kind": r.kind,
                    "scope": r.scope,
                    "body": json.loads(r.body) if isinstance(r.body, str) else r.body,
                }
                for r in records
            ]
            save(path.parent / "journal.json", rows)
    finally:
        await pool.close()
    return observations


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    observations = asyncio.run(journals(args.out))
    rows = [score(path) for _, path in sorted(observations.items())]
    for r in rows:
        r["status"] = "passed" if all(r["checks"].values()) and not r["gaps"] else "partial"
    save(args.out / "activation-register.json", rows)
    lines = [
        "# Session 1 activation and binding register",
        "",
        "Each observation links to the scoped inputs, journal, transfer receipts and output bytes.",
        "",
        "| Arm | Result | Evidence |",
        "| --- | --- | --- |",
    ]
    for r in rows:
        gaps = [k for k, v in r["checks"].items() if not v] + r["gaps"]
        proof = Path(r.get("verification", Path(r["evidence"]) / "observation.json"))
        link = proof.relative_to(args.out).as_posix()
        lines.append(f"| {r['arm']} | {r['status']}. {' '.join(gaps)} | [run evidence]({link}) |")
    (args.out / "activation-register.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print({state: sum(r["status"] == state for r in rows) for state in ("passed", "partial")})
