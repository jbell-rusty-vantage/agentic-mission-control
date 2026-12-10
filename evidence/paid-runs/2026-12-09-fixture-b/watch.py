import json, subprocess, sys, time, pathlib
# usage: watch.py RUN_ID START_N MAX_SECONDS  -> polls show_run + list_units every 25s, logs each call
here = pathlib.Path(__file__).parent
run, n, maxs = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
t0 = time.time()
def call(name, body):
    global n
    out = subprocess.run([sys.executable, str(here/"api.py"), str(n), "reads", name, json.dumps(body)], capture_output=True, text=True).stdout
    d = json.loads(out.split("\n", 1)[1])
    rep = d.get("reply", d)
    return rep
while True:
    r = call("show_run", {"run_id": run})
    st = r.get("status"); units = {k: v for k, v in (r.get("units") or {}).items() if v}
    o = f"status {st}, result {r.get('result')}, accepted {r.get('accepted')}, units {units}, waiting {r.get('waiting')}, ticks {r.get('ticks')}"
    subprocess.run([sys.executable, str(here/"log.py"), str(n), "show_run", json.dumps({"run_id": run}), o]); print(n, "show_run", o, flush=True); n += 1
    u = call("list_units", {"run_id": run})
    rows = u.get("units", u)
    o = "; ".join(f"{x.get('address')} {x.get('status')} wait={x.get('wait_reason')} result={x.get('release_result', x.get('result'))}" for x in (rows if isinstance(rows, list) else [])) or json.dumps(u)[:200]
    subprocess.run([sys.executable, str(here/"log.py"), str(n), "list_units", json.dumps({"run_id": run}), o]); print(n, "list_units", o, flush=True); n += 1
    if isinstance(rows, list) and any(x.get('settlement') == 'fault' for x in rows):
        print("FAULT", json.dumps(rows)); break
    if st in ("succeeded", "failed", "cancelled", "completed", "ended", "accepted", "rejected") or r.get("ended_at"):
        print("ENDED", json.dumps(r)); break
    if time.time() - t0 > maxs:
        print("TIMEOUT"); break
    time.sleep(25)
