import json, subprocess, sys, os
RUN="e6956bf3-08f5-5e50-8c99-7ce72b9505b6"
os.makedirs("bodies",exist_ok=True)
for n in sys.argv[1:]:
    addr=f"answer/attempt:1/session:1/entry:{n}"; off=0; text=""
    while True:
        args=["mc.py","cli","open","--run-id",RUN,"--address",addr]
        if off: args+=["--offset",str(off)]
        r=subprocess.run([sys.executable,*args],capture_output=True,text=True,encoding="utf-8",errors="replace")
        head,body=r.stdout.split("\n",1); d=json.loads(body.strip())
        if "reply" not in d: print(head, body[:600]); break
        rep=d["reply"]; text+=rep.get("text") or ""
        print(head, "offset",rep.get("offset"),"got",len(rep.get("text") or ""),"next",rep.get("next"),"size",rep.get("size"),"redacted",rep.get("redacted"))
        if rep.get("next") is None: break
        off=rep["next"]
    open(f"bodies/entry-{n}.txt","w",encoding="utf-8").write(text)
