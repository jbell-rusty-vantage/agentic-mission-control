"""Match an exclusive proof ledger interval to the MC record by model and token counts.

Reserve one interval for one workflow. Parallel stages inside it are expected. The
comparison is a multiset, not an assertion that a vendor call ID can be inferred
from the time at which an agent returned. An ambiguous interval stays partial.
"""

import argparse
import json
from collections import Counter
from contextlib import closing
from decimal import Decimal
from pathlib import Path

from tools.dev.runs import check_evidence, evidence, open_client
from tools.fixtures.graph.proof_budget import LEDGER, NANO, PRICES, connect
from tools.record.paid_transcript import pages


def watermark(ledger):
    with closing(connect(ledger)) as db:
        return db.execute(LEDGER["watermark"]).fetchone()[0]


def money(nano):
    return format(Decimal(nano) / NANO, "f")


def price(read, run_id, ledger, after, through):
    if not 0 <= after <= through <= watermark(ledger):
        raise ValueError("Invalid ledger interval")
    view = read("run_show", {"run_id": run_id})
    if view["run_id"] != run_id:
        raise ValueError("Wrong run")
    with closing(connect(ledger)) as db:
        billed = db.execute(
            LEDGER["interval"],
            (after, through),
        ).fetchall()
    complete = bool(view["ended_at"]) and len(billed) == through - after > 0
    usage = Counter()
    pending = 0
    settled = 0
    uncertain = []
    for model, prompt, completion, cost, reserve, index, fingerprint in billed:
        if cost is None:
            pending += reserve
            repeat = next(
                (
                    r[5]
                    for r in billed
                    if r[5] > index and r[0] == model and r[6] == fingerprint and r[3] is not None
                ),
                None,
            )
            uncertain.append(
                {
                    "row": index,
                    "model": model,
                    "reserved_usd": money(reserve),
                    "later_identical_settled_row": repeat,
                }
            )
            complete = False
            continue
        rate = PRICES[model]
        if not rate.output_nano or cost != rate.input_nano * prompt + rate.output_nano * completion:
            raise ValueError("Non-chat charge or unknown price in proof interval")
        usage[model, prompt, completion] += 1
        settled += cost
    observed = Counter()
    totals = Counter(input_tokens=0, output_tokens=0, cache_read_tokens=0)
    calls = []
    for row in pages(read, run_id, "run_entries", "entries", limit=100, budget=32000):
        if row["kind"] != "model_call":
            continue
        facts = row["facts"]
        if row["state"] != "closed" or facts.get("usage_observed") is not True:
            complete = False
            continue
        model = facts.get("response_model")
        values = {k: facts.get(k, 0) for k in totals}
        if model not in PRICES or any(type(v) is not int or v < 0 for v in values.values()):
            complete = False
            continue
        prompt, completion = values["input_tokens"], values["output_tokens"]
        observed[model, prompt, completion] += 1
        totals.update(values)
        rate = PRICES[model]
        calls.append(
            {
                "address": row["address"],
                "position": row["position"],
                "model": model,
                **values,
                "standard_usd": money(prompt * rate.input_nano + completion * rate.output_nano),
            }
        )
    models = sorted({call["model"] for call in calls})
    standard = sum(Decimal(call["standard_usd"]) for call in calls)
    return {
        "run": {"run_id": run_id, "position": view["position"]},
        "model": ", ".join(models) or "unresolved",
        "closed_model_calls": calls,
        "recorded_totals": dict(totals),
        "recorded_usd": format(standard, "f"),
        "whole_run_priced_from_record": complete and usage == observed,
        "basis": "Standard rates before cache discounts. Matched by exact model and token counts.",
        "ledger": {
            "after": after,
            "through": through,
            "requests": len(billed),
            "settled_usd": money(settled),
            "pending_usd": money(pending),
            **(
                {"unresolved": uncertain, "upper_bound_usd": money(settled + pending)}
                if uncertain
                else {}
            ),
            "unmatched_requests": sum((usage - observed).values()),
            "unmatched_calls": sum((observed - usage).values()),
        },
    }


def export(client, run_id, folder, objective, ledger, after, through):
    receipt = price(client.read, run_id, ledger, after, through)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "usage.json"
    path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    evidence(client, run_id, folder, objective, path)
    if failures := check_evidence(folder):
        raise ValueError(failures)
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger", type=Path)
    parser.add_argument("run")
    parser.add_argument("--profile")
    parser.add_argument("--objective", required=True)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--after", required=True, type=int)
    parser.add_argument("--through", required=True, type=int)
    args = parser.parse_args()
    client = open_client(args.profile)
    try:
        result = export(
            client, args.run, args.out, args.objective, args.ledger, args.after, args.through
        )
        print(json.dumps(result["ledger"]))
        if not result["whole_run_priced_from_record"]:
            raise SystemExit("Partial record. Preserve unresolved reservations.")
    finally:
        client.http.close()
