import json, sys, urllib.request, urllib.error, pathlib
# usage: api.py N reads|acts name 'BODY_JSON' [manifest_path]
n, mode, name, body = sys.argv[1:5]
body = json.loads(body)
if len(sys.argv) > 5:
    body["manifest"] = pathlib.Path(sys.argv[5]).read_text(encoding="utf-8")
prof = json.load(open("C:/Users/Abelo/.missionctl/belllabs-local-fixture-a.json"))
req = urllib.request.Request(f"{prof['server']}/v1/{mode}/{name}", data=json.dumps(body).encode(), method="POST",
    headers={"Authorization": f"Bearer {prof['token']}", "Content-Type": "application/json"})
try:
    with urllib.request.urlopen(req) as r:
        status, text = r.status, r.read().decode()
except urllib.error.HTTPError as e:
    status, text = e.code, e.read().decode()
out = pathlib.Path(__file__).parent / "out" / f"{n}-{name}.json"
out.write_text(text, encoding="utf-8")
print(f"status={status}")
print(text)
