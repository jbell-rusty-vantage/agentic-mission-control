import json, subprocess, sys, time, os
RUN = "e6956bf3-08f5-5e50-8c99-7ce72b9505b6"
t0 = time.time()
def call(op):
    r = subprocess.run([sys.executable, "mc.py", "cli", op, "--run-id", RUN], capture_output=True, text=True, encoding="utf-8", errors="replace")
    body = r.stdout.split("\n", 1)[1] if "\n" in r.stdout else r.stdout
    try:
        return json.loads(body.strip().split("\n--stderr--")[0])
    except Exception:
        return {"raw": body[:500]}
while True:
    s = call("show_run"); u = call("list_units")
    rep = s.get("reply", {})
    units = [(x.get("address"), x.get("status"), x.get("wait_reason")) for x in u.get("reply", {}).get("units", [])] if isinstance(u.get("reply"), dict) else u
    print(f"t={int(time.time()-t0)}s status={rep.get('status')} result={rep.get('result')} units={units}", flush=True)
    if rep.get("status") not in ("active", "starting", "sealed", None) or rep.get("ended_at"):
        break
    if time.time() - t0 > 900:
        print("TIMEOUT 15 min", flush=True); break
    time.sleep(25)
