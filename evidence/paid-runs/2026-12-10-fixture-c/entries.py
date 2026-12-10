import json, subprocess, sys
RUN="e6956bf3-08f5-5e50-8c99-7ce72b9505b6"; ADDR="answer/attempt:1/session:1"
after=None; rows=[]
while True:
    args=["mc.py","cli","list_entries","--run-id",RUN,"--address",ADDR,"--limit","100"]
    if after is not None: args+=["--after",str(after)]
    r=subprocess.run([sys.executable,*args],capture_output=True,text=True,encoding="utf-8",errors="replace")
    head,body=r.stdout.split("\n",1)
    d=json.loads(body.strip())
    if "reply" not in d: print(head, body[:800]); break
    rep=d["reply"]
    print(head, "entries", len(rep["entries"]), "next", rep.get("next"), "over_budget", rep.get("over_budget"), "chars", rep.get("chars"))
    rows+=rep["entries"]
    after=rep.get("next")
    if not after: break
json.dump(rows,open("entries-session.json","w"),indent=1)
for e in rows:
    if e["kind"]=="point": continue
    f=dict(e.get("facts") or {})
    for k in ("handle","tools_hash","sandbox"): f.pop(k,None)
    b=e.get("body") or {}
    print(e["address"].split("/")[-1], e["kind"], json.dumps(f)[:400], "| body", b.get("size"), b.get("media_type"), b.get("state"), "| ex", (e.get("excerpt") or "")[:160].replace("\n"," "))
