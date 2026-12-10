import json, sys
# usage: log.py N operation 'ARGS_JSON' 'outcome'
n, op, args, outcome = sys.argv[1:5]
with open("D:/dev/BellLabs/platform/agentic-mission-control/evidence/paid-runs/2026-12-09-fixture-a/call-log.jsonl", "a", encoding="utf-8") as f:
    f.write(json.dumps({"n": int(n), "operation": op, "args": json.loads(args), "outcome": outcome}) + "\n")
