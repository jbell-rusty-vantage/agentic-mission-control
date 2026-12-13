"""Exercise a bounded sponsor's signed USD change against observed fixture usage."""

import argparse
import sys
import threading
from copy import deepcopy
from decimal import Decimal
from http.server import ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

import yaml
from tests.conformance.fixtures.loop_chat_gateway import LoopGateway
from tools.dev.runs import Refused
from tools.fixtures.graph.graph_covered_fixture import start_checked, wait_for
from tools.fixtures.graph.graph_session import save
from tools.fixtures.graph.provision_catalog_fixture import ROOT, Fixture


class PricedGateway(LoopGateway):
    prompt_tokens = 11
    completion_tokens = 7


def refusal_code(act):
    """The code of the refusal `act()` gets: since U23 a stale or foreign budget raise is a
    refusal (TARGET_CHANGED, TARGET_UNAVAILABLE), never a receipt. A page client raises it; an
    envelope carries it."""
    try:
        answer = act()
    except Refused as refusal:
        return refusal.codes[0] if refusal.codes else None
    refusals = (answer or {}).get("refusals") or [{}]
    return refusals[0].get("code")


def seed(out):
    ref = "model:session3-budget@1"
    owner = ROOT / "deployments/local/.generated/profile/.missionctl/belllabs-local.json"
    fixture = Fixture(owner, None, {}, "s3-budget-" + uuid4().hex[:8] + "-")
    fixture.mint("publisher", "publisher", "priced-model", [], ["model:session3-budget"])
    model = yaml.safe_load(
        (
            ROOT
            / "tests/acceptance/data/08_agent_configuration/sdk_gateway/items/model"
            / "release-gateway@1.yaml"
        ).read_bytes()
    )["body"]
    model.update(model="session3-budget", base_url="http://127.0.0.1:18972/v1")
    item = {"document": yaml.safe_dump({"ref": ref, "body": model})}
    first = fixture.call("publisher", "catalog_put", item)
    again = fixture.call("publisher", "catalog_put", item)
    assert first["hash"] == again["hash"]
    save(out / "priced-model.json", first)


def inspect(sponsor, out, run):
    sponsor.modes["run_spend"] = "read"
    query = {"run_id": run}
    final = sponsor.call("run_spend", query)["receipt"]
    assert final["state"] == "found" and final["version"] >= 2
    frozen = sponsor.call("run_spend", {**query, "through": final["through"]})["receipt"]
    assert final == frozen
    postings = final["postings"]
    assert postings and all(Decimal(p["quantity"]) == 18 for p in postings)
    assert len({row["receipt"] for row in postings}) == len(postings)
    assert (
        sum(Decimal(p["amount_usd"]) for p in postings)
        == Decimal(final["amount_usd"])
        == Decimal("0.0018") * len(postings)
    )
    save(out / run / "money.json", final)


def drive(sponsor, out, *, waiter_arm="single"):
    sponsor.modes["run_spend"] = "read"
    policy = {
        "expected_version": 0,
        "maximum_usd": "10.00",
        "price_ref": "fixture:measured@1",
        "usd_per_token": "0.0001",
    }
    configured = sponsor.act("control_budget", policy)["receipt"]
    assert configured["state"] == "configured", configured
    save(
        out / "sponsor-policy.json",
        {
            "payer": str(sponsor.person),
            "policy": policy,
            "receipt": configured,
            "act": sponsor.last_act,
        },
    )
    doc = yaml.safe_load((ROOT / "tools/dev/graph_steering_control.yaml").read_bytes())
    env = doc["workflow"]["environment"]
    env.update(
        provider="provider:deep_agents@0.7.43",
        model="model:session3-budget@1",
        budget={"scope": "run", "money": {"currency": "USD", "maximum": "0.0018"}},
    )
    if waiter_arm != "single":
        writer = doc["workflow"]["stages"][0]
        doc["workflow"]["stages"] = [writer, {**deepcopy(writer), "key": "sibling"}]
    doc["workflow"]["key"] = "graph-budget-" + uuid4().hex[:12]
    run = start_checked(yaml.safe_dump(doc).encode(), sponsor, sponsor, out, {})
    folder = out / run
    print(run, flush=True)
    target = {"run_id": run, "address": "", "attempt": 0, "generation": 1}

    def account():
        return sponsor.call("run_spend", {"run_id": run})["receipt"]

    required = 1 if waiter_arm == "single" else 2
    parked = wait_for(
        lambda: snap if len((snap := account())["waiters"]) == required else None,
        "Budget origins did not open",
        120,
    )
    save(folder / "parked.json", parked)
    first, *others = sorted(parked["waiters"], key=lambda w: w["display"]["address"])
    selector = first["selector"]
    assert first["state"] == "parked" and first["display"]["saved"]["plan_hash"]
    assert all(w["display"]["saved"]["workspace_hash"] for w in parked["waiters"])
    units = wait_for(
        lambda: [
            u
            for u in sponsor.call("run_units", {"run_id": run})["units"]
            if u["status"] == "paused"
        ],
        "Exhausted budget did not park the addressed worker",
        100,
    )
    payload = {
        "account": run,
        "metric": "USD",
        "new_ceiling": "2.00",
        "expected_version": 1,
        "waiters": [selector],
    }
    request = {"target": target, "kind": "raise_budget", "payload": payload}
    for label, waiters in (
        ("omitted", []),
        ("changed_display", [{**selector, "display_hash": "sha256:" + "0" * 64}]),
    ):
        code = refusal_code(
            lambda waiters=waiters: sponsor.act(
                "control_command", {**request, "payload": {**payload, "waiters": waiters}}
            )
        )
        assert code == "TARGET_CHANGED" and account()["version"] == 1, code
        save(folder / (label + ".json"), {"refused": code})
    if waiter_arm == "selection":
        from fixture_people import SignedPage

        neighbor = SignedPage("Ada")
        try:
            refused = refusal_code(lambda: neighbor.act("control_command", request))
            assert refused == "TARGET_UNAVAILABLE" and account()["version"] == 1, refused
            save(folder / "wrong-person.json", {"person": str(neighbor.person), "receipt": refused})
        finally:
            neighbor.http.close()
    if waiter_arm == "race":
        from fixture_people import body

        pending, display = sponsor.stage("control_command", request)
        address = first["display"]["address"]
        stop = sponsor.act(
            "control_command",
            {"target": {**target, "address": address}, "kind": "stop", "payload": {}},
        )["receipt"]
        assert stop["state"] == "applied", stop
        stale = refusal_code(lambda: body(sponsor.confirm(pending), "confirm raced budget"))
        won = account()
        assert stale == "TARGET_CHANGED" and won["version"] == 1, stale
        assert next(w for w in won["waiters"] if w["selector"] == selector)["state"] == "stopped"
        save(
            folder / "stop-race.json",
            {
                "pending_act": pending,
                "display": display,
                "stop": stop,
                "confirmation": stale,
                "account": won,
            },
        )
        first = others.pop()
        payload["waiters"] = [first["selector"]]
    above = refusal_code(
        lambda: sponsor.act(
            "control_command", {**request, "payload": {**payload, "new_ceiling": "20"}}
        )
    )
    assert above == "TARGET_CHANGED", above
    rid = uuid4().hex
    raised = sponsor.act("control_command", request, rid)["receipt"]
    act = sponsor.last_act
    repeated = sponsor.act("control_command", request, rid)["receipt"]
    stale = refusal_code(
        lambda: sponsor.act(
            "control_command", {**request, "payload": {**payload, "new_ceiling": "3"}}
        )
    )
    save(
        folder / "raise.json",
        {
            "paused": units,
            "page_act": act,
            "request": request,
            "id": rid,
            "above_sponsor": above,
            "raised": raised,
            "duplicate": repeated,
            "stale_expected_version": stale,
        },
    )
    assert raised == repeated and raised["state"] == "applied" and stale == "TARGET_CHANGED"
    if others:
        assert len(others) == 1

        def partial_release():
            snap = account()
            return snap if any(w["state"] == "consumed" for w in snap["waiters"]) else None

        partial = wait_for(partial_release, "Selected task was not re-admitted")
        assert (
            next(w for w in partial["waiters"] if w["selector"] == others[0]["selector"])["state"]
            == "parked"
        )
        save(folder / "partial-release.json", partial)
        second = {
            **payload,
            "new_ceiling": "3",
            "expected_version": 2,
            "waiters": [others[0]["selector"]],
        }
        next_raise = sponsor.act("control_command", {**request, "payload": second})["receipt"]
        assert next_raise["state"] == "applied", next_raise
        save(
            folder / "second-raise.json",
            {"payload": second, "receipt": next_raise, "act": sponsor.last_act},
        )
    final = wait_for(
        lambda: (
            r if (r := sponsor.call("run_show", {"run_id": run}))["status"] == "ended" else None
        ),
        "Run did not finish after raise",
        120,
    )
    save(folder / "final.json", final)
    if waiter_arm != "race":
        assert final["accepted"]
    settled = account()
    assert all(w["state"] in {"stopped", "consumed"} for w in settled["waiters"])
    assert all(
        w["opened"] < w["wake"] < w["consumed"]
        for w in settled["waiters"]
        if w["state"] == "consumed"
    )
    save(folder / "final-money.json", settled)
    return run


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["seed", "run", "inspect", "selection", "race"])
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--people", required=True, type=Path)
    parser.add_argument("--run-id")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    if args.action == "seed":
        seed(args.out)
        sys.exit(0)
    sys.path.insert(0, str(args.people))
    from fixture_people import SignedPage

    sponsor = SignedPage("Iris")
    try:
        if args.action == "inspect":
            inspect(sponsor, args.out, args.run_id)
        else:
            with ThreadingHTTPServer(("127.0.0.1", 18972), PricedGateway) as server:
                server.holds = args.out
                threading.Thread(target=server.serve_forever, daemon=True).start()
                try:
                    drive(
                        sponsor,
                        args.out,
                        waiter_arm=args.action
                        if args.action in {"selection", "race"}
                        else "single",
                    )
                finally:
                    server.shutdown()
    finally:
        sponsor.http.close()
