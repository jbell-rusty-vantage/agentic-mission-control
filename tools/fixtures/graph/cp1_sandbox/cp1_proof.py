"""Drive Checkpoint 1's sandbox proof through the public API and judge it against expected.json.

The driver only submits (check, submit, approve, start), acts as the person, and reads back: the
record, the launch plan, the stage's sealed configuration, the outputs, the sandbox and exit_event
rows (read-only), and the engine's containers and networks. It keeps the first divergent receipt
of each arm. Secret values are markers: compared in memory, never written.

From the repository root with PYTHONPATH set to it, on this checkout's disposable stack:
  python tools/fixtures/graph/cp1_sandbox/cp1_proof.py provision --runs DIR --seed-refs FILE
  python tools/fixtures/graph/cp1_sandbox/cp1_proof.py run --runs DIR --seed-refs FILE --arm ARM
  python tools/fixtures/graph/cp1_sandbox/cp1_proof.py negatives --runs DIR --seed-refs FILE
ARM is one of docker-locked, docker-networked, docker-networked-live, langsmith-networked,
default-sandbox, owner-example, daytona-locked, owner-example-daytona. `default-sandbox` lands
on the installation's default provider, `--default-provider` (docker unless the stack sets
MC_SANDBOX_PROVIDER).
"""

import argparse
import asyncio
import base64
import json
import os
import re
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
import yaml
from tools.dev.planes import read_env_file
from tools.dev.runs import Client
from tools.fixtures.graph.cp1_sandbox import cp1_items as cases
from tools.fixtures.graph.provision_catalog_fixture import ROOT
from tools.record.paid_transcript import pages

from mission_control.adapters.local.missionctl_profile import read_profile_file
from mission_control_db_contract.disposable import find_admin_url

OWNER = ROOT / "deployments/local/.generated/profile/.missionctl/belllabs-local.json"
SANDBOX_ID = re.compile(r"^mc-[0-9a-f]{32}$")
SECRET_ENV = {
    "tavily": "TAVILY_API_KEY",
    "firecrawl": "FIRECRAWL_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "langsmith": "LANGSMITH_API_KEY",
    "daytona": "MC_DAYTONA_API_KEY",
}
SECRET_HOSTS = {
    "tavily": ["api.tavily.com", "mcp.tavily.com"],
    "firecrawl": ["api.firecrawl.dev", "mcp.firecrawl.dev"],
    "openai": ["api.openai.com"],
    "anthropic": ["api.anthropic.com"],
    "langsmith": ["api.smith.langchain.com"],
    "daytona": ["api.daytona.com"],
}
# Read-only queries, kept in a file of their own (the sql.string rule); the driver writes nothing.
SQL = {
    label: statement.strip().rstrip(";")
    for part in Path(__file__).with_name("cp1_reads.sql").read_text(encoding="utf-8").split("-- ")
    if part.strip()
    for label, statement in [part.split("\n", 1)]
}
CEILING = [
    "*.tavily.com",
    "*.firecrawl.dev",
    "api.openai.com",
    "api.anthropic.com",
    "*.smith.langchain.com",
    "api.daytona.com",
    "docs.langchain.com",
    "github.com",
    "example.com",
    "example.org",
]


def missionctl(*words, value=None):
    """`missionctl` as a person runs it on this disposable stack, a secret's value on stdin."""
    profile = ROOT / "deployments/local/.generated/profile"
    exe = ROOT / ".venv/Scripts/missionctl.exe"
    done = subprocess.run(
        [str(exe), *words, "--json"],
        cwd=ROOT,
        input=None if value is None else value + "\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=120,
        env={**os.environ, "HOME": str(profile), "USERPROFILE": str(profile)},
    )
    try:
        envelope = json.loads(done.stdout)
    except ValueError:
        envelope = {"stdout": done.stdout[-400:], "stderr": done.stderr[-400:]}
    return done.returncode, envelope


class Divergence(Exception):
    pass


# ----------------------------------------------------------------------------- markers


class Markers:
    """The secret values of the canonical .env, held only in memory."""

    def __init__(self, seed):
        env = read_env_file(ROOT / ".env")
        self.values = {}
        for key, var in SECRET_ENV.items():
            value = env.get(var, "")
            if len(value) >= 8:
                self.values[seed["secret_names"][key]] = value
        self.found = []

    def scrub(self, text, where):
        for name, value in self.values.items():
            if value in text:
                self.found.append({"secret": name, "where": where})
                text = text.replace(value, f"[MARKER:{name}]")
        return text


class Evidence:
    def __init__(self, folder, markers):
        self.folder = folder
        self.markers = markers
        folder.mkdir(parents=True, exist_ok=True)

    def save(self, name, obj):
        text = json.dumps(obj, indent=2, ensure_ascii=False, default=str) + "\n"
        text = self.markers.scrub(text, name)
        (self.folder / name).write_text(text, encoding="utf-8", newline="\n")
        return name

    def raw(self, name, data):
        text = data.decode("utf-8", "replace") if isinstance(data, bytes) else data
        (self.folder / name).write_text(
            self.markers.scrub(text, name), encoding="utf-8", newline="\n"
        )
        return name


# ----------------------------------------------------------------------------- the API


class Api:
    """Calls by explicit route, so a new operation needs no registry snapshot."""

    def __init__(self, ev):
        self.client = Client(read_profile_file(OWNER))
        self.ev = ev
        self.n = 0

    def raw(self, family, op, fields, document=None):
        headers = {"MC-Request-Id": uuid4().hex}
        if document is None:
            r = self.client.http.post(f"/v1/{family}/{op}", json=fields, headers=headers)
        else:
            parts = {
                "manifest": ("manifest.yaml", document),
                "request": (None, json.dumps(fields), "application/json"),
            }
            r = self.client.http.post(f"/v1/{family}/{op}", files=parts, headers=headers)
        try:
            env = r.json()
        except ValueError:
            env = {"text": r.text}
        self.n += 1
        if self.ev is not None:
            self.ev.save(
                f"api-{self.n:03d}-{op}.json",
                {
                    "status": r.status_code,
                    "request": {k: ("<value>" if k == "value" else v) for k, v in fields.items()},
                    "envelope": env,
                },
            )
        return r.status_code, env

    def act(self, op, fields, document=None):
        status, env = self.raw("acts", op, fields, document)
        if status != 200 or env.get("reply") is None:
            raise Divergence(f"{op} refused: {json.dumps(env)[:600]}")
        return env["reply"]

    def read(self, op, fields):
        status, env = self.raw("reads", op, fields)
        if status != 200 or env.get("reply") is None:
            raise Divergence(f"{op} refused: {json.dumps(env)[:600]}")
        return env["reply"]

    def tool(self, name, fields):
        """An operation through the MCP surface (catalog_put takes its document there)."""
        r = self.client.http.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": name, "arguments": fields},
            },
        )
        result = r.json().get("result", {})
        wire = result.get("structuredContent", {})
        self.n += 1
        if self.ev is not None:
            self.ev.save(f"api-{self.n:03d}-{name}.json", {"status": r.status_code, "wire": wire})
        if result.get("isError") or wire.get("reply") is None:
            raise Divergence(f"{name} refused: {json.dumps(wire)[:600]}")
        return wire["reply"]

    def quiet_read(self, op, fields):
        r = self.client.http.post(
            f"/v1/reads/{op}", json=fields, headers={"MC-Request-Id": uuid4().hex}
        )
        env = r.json()
        if r.status_code != 200 or env.get("reply") is None:
            raise Divergence(f"{op} refused: {json.dumps(env)[:400]}")
        return env["reply"]


# ----------------------------------------------------------------------------- read-backs


def tenant_id():
    installation = ROOT / "deployments/local/.generated/installation.yaml"
    return str(yaml.safe_load(installation.read_text(encoding="utf-8"))["tenant"]["id"])


def db(query, *args):
    async def go():
        conn = await asyncpg.connect(find_admin_url(ROOT))
        try:
            await conn.execute(SQL["as_owner"])
            await conn.fetch(SQL["tenant"], tenant_id())
            return [dict(r) for r in await conn.fetch(query, *args)]
        finally:
            await conn.close()

    return asyncio.run(go())


def docker(*args):
    out = subprocess.run(["docker", *args], capture_output=True, text=True, check=False)
    return out.stdout.strip()


def engine_snapshot():
    return {
        "containers": docker("ps", "-a", "--format", "{{.Names}}", "--filter", "name=mc-").split(),
        "networks": docker(
            "network", "ls", "--format", "{{.Name}}", "--filter", "name=mc-net-"
        ).split(),
    }


def sandbox_containers(names):
    return [n for n in names if SANDBOX_ID.match(n) or n.startswith(("mc-sbx-", "mc-prepare-"))]


def entries(api, run_id):
    return list(pages(api.quiet_read, run_id, "run_entries", "entries", limit=100))


def open_body(api, run_id, address):
    pieces, offset = [], 0
    while True:
        page = api.quiet_read(
            "run_entry", {"run_id": run_id, "address": address, "offset": offset, "limit": 32000}
        )
        if page["state"] != "present":
            return None
        text = page.get("text")
        pieces.append(text.encode() if text is not None else base64.b64decode(page["base64"]))
        if page["next"] is None:
            return b"".join(pieces).decode("utf-8", "replace")
        offset = page["next"]


def read_output(api, run_id, stage, name):
    fields = {"run_id": run_id, "address": stage, "attempt": 1, "output": name, "revision": 1}
    revision = api.quiet_read("run_output", fields)["revision"]
    data = bytearray()
    while True:
        reply = api.quiet_read("run_output_body", fields | {"offset": len(data), "limit": 32000})
        if reply["state"] != "available":
            raise Divergence(f"run_output_body state {reply['state']}")
        data.extend(base64.b64decode(reply["data_base64"]))
        if reply["next_offset"] is None:
            break
    return revision, bytes(data)


def stage_configuration(run_id, stage):
    rows = db(SQL["run_configuration"], UUID(run_id))
    if not rows:
        return None, None
    tenant, hashes = rows[0]["tenant_id"], rows[0]["stage_configurations"]
    hashes = json.loads(hashes) if isinstance(hashes, str) else hashes
    digest = hashes.get(stage)
    from tests.acceptance.catalog_seal_walk import reopen

    env = read_env_file(ROOT / "deployments/local/.generated/local.env")
    return digest, asyncio.run(reopen(env, tenant, digest))


def sandbox_rows(run_id):
    return db(SQL["sandbox_rows"], UUID(run_id))


def exit_events(sandbox_id):
    return db(SQL["exit_events"], sandbox_id)


# ----------------------------------------------------------------------------- one run


def launch(api, ev, manifest, inputs, timeout):
    ev.raw("manifest.yaml", manifest)
    declared = {i["name"] for i in yaml.safe_load(manifest)["workflow"].get("inputs", [])}
    inputs = {k: v for k, v in inputs.items() if k in declared}
    composed = api.act("workflow_compose", {}, manifest)
    # The check's result is the compose reply's `check`, null when validate refused.
    checked = composed.get("check") or composed
    ev.save("check.json", checked)
    if composed.get("outcome") != "passed":
        refusals = checked.get("refusals") or composed.get("validate", {}).get("refusals")
        raise Divergence(
            f"workflow_compose {composed.get('outcome')}: {json.dumps(refusals)[:800]}"
        )
    seal = api.act(
        "launch_submit",
        {
            "workflow_id": checked["workflow_id"],
            "lock_hash": checked["lock"]["hash"],
            "inputs": inputs,
        },
        manifest,
    )
    run_id = seal["run_id"]
    plan = api.read("launch_plan", {"run_id": run_id})
    ev.save("plan.json", plan)
    api.act(
        "launch_approve",
        {k: seal[k] for k in ("approval_id", "configuration_hash", "plan_hash")}
        | {"renderer_version": plan["renderer_version"], "answer": "yes"},
    )
    started = api.act("launch_start", {"run_id": run_id})
    start_at = datetime.now(UTC)
    deadline = time.monotonic() + timeout
    while True:
        view = api.quiet_read("run_show", {"run_id": run_id})
        if view["status"] == "ended" or time.monotonic() > deadline:
            break
        time.sleep(3)
    ev.save("run.json", {"seal": seal, "started": started, "run_show": view})
    return run_id, plan, view, start_at


def collect(api, ev, run_id, stage, live=False):
    rows = entries(api, run_id)
    opened = []
    for row in rows:
        if row.get("body") and row["kind"] in (
            "session_started",
            "shell",
            "message",
            "plan_delivered",
            "tool_call",
            "fault",
            "output_submitted",
            "output_refused",
        ):
            body = open_body(api, run_id, row["address"])
            opened.append({**row, "text": body})
        else:
            opened.append({**row, "text": None})
    ev.save("entries.json", opened)
    digest, cfg = stage_configuration(run_id, stage)
    ev.save("configuration.json", {"hash": digest, "configuration": cfg})
    sboxes = sandbox_rows(run_id)
    ev.save("sandbox-rows.json", sboxes)
    events = {s["id"]: exit_events(s["id"]) for s in sboxes}
    if sboxes:
        time.sleep(3)  # EXIT_BATCH_SECONDS
        events = {s["id"]: exit_events(s["id"]) for s in sboxes}
    ev.save("exit-events.json", events)
    return opened, cfg, sboxes, events


def session_sandbox(opened, where="body"):
    """session_started's member `sandbox`: from the body (spec 10 5.6, 7.10) or, as Builder B
    records it, from the entry's facts."""
    out = []
    for r in opened:
        if r["kind"] != "session_started":
            continue
        if where == "facts":
            out.append((r.get("facts") or {}).get("sandbox"))
            continue
        try:
            out.append(json.loads(r.get("text") or "{}").get("sandbox"))
        except ValueError:
            out.append("unparsed")
    return out


def shells(opened):
    """One row per `shell` entry as run_entries gives it: open and close facts merged, the body
    the output the session received (the command's open body is not returned by `run_entry`)."""
    pairs = []
    for r in opened:
        if r["kind"] != "shell":
            continue
        facts = r.get("facts") or {}
        text, command = r.get("text"), None
        try:
            # From 5dbe2c28 the close body is {"command", "output"} (lead's reading Q-CP1-9).
            body = json.loads(text or "")
            if isinstance(body, dict) and "output" in body:
                text, command = body["output"], body.get("command")
        except ValueError:
            pass
        pairs.append(
            {
                "command": command,
                "output": text,
                "open_facts": facts,
                "close_facts": facts,
                "state": r["state"],
            }
        )
    return pairs


class Judge:
    def __init__(self, ev, arm):
        self.ev, self.arm, self.rows, self.first = ev, arm, [], None
        self.start = datetime.now(UTC)

    def __call__(self, pid, ok, observed, receipt=None):
        state = "pass" if ok else "fail"
        self.rows.append({"id": pid, "state": state, "observed": observed, "receipt": receipt})
        if not ok and self.first is None:
            self.first = {"id": pid, "observed": observed, "receipt": receipt}
            self.ev.save("divergence.json", self.first)

    def block(self, pid, why):
        self.rows.append({"id": pid, "state": "blocked", "observed": why})
        if self.first is None:
            self.first = {"id": pid, "observed": why}
            self.ev.save("divergence.json", self.first)

    def note(self, pid, ok):
        """An observation beside expected.json, never a verdict row."""
        self.rows.append({"id": pid, "state": "note:" + ("yes" if ok else "no")})

    def waits(self, pid, state, why):
        """A row another builder's work must land first; never a pass, never a divergence."""
        self.rows.append({"id": pid, "state": state, "observed": why})

    def done(self, extra=None):
        verdict = {
            "arm": self.arm,
            "rows": self.rows,
            "first_divergence": self.first,
            **(extra or {}),
        }
        self.ev.save("verdict.json", verdict)
        return verdict


def leaves_text(plan):
    return json.dumps(plan.get("leaves", plan), ensure_ascii=False)


def judge_proof(
    j, arm, plan, view, opened, cfg, sboxes, events, report, recipe, seed, before, provider=None
):
    network = "networked" if arm in ("networked", "langsmith") else "locked"
    provider = provider or ("langsmith" if arm == "langsmith" else "docker")
    leaves = leaves_text(plan)
    p = {"locked": "L", "networked": "N", "langsmith": "S", "default": "D"}[arm]
    if provider == "daytona":
        p = "Y" + p
    j(
        f"{p}-plan-sandbox",
        f"works in a {network} sandbox of `{provider}`" in leaves and recipe["image"] in leaves,
        "plan leaves",
        "plan.json",
    )
    if arm == "networked":
        name = seed["secret_names"]["tavily"]
        j("N2-reach", "It may reach: api.tavily.com." in leaves, "plan leaves", "plan.json")
        j(
            "N2-key",
            f"The key `{name}` is added, outside the sandbox, to requests for api.tavily.com."
            in leaves,
            "plan leaves",
            "plan.json",
        )
    sb = (cfg or {}).get("sandbox")
    j(
        f"{p}-config",
        isinstance(sb, dict)
        and sb.get("network") == network
        and sb.get("provider") == provider
        and sb.get("size") == "small"
        and sb.get("image") == recipe["image"],
        sb,
        "configuration.json",
    )
    j(
        f"{p}-run",
        view["status"] == "ended"
        and view.get("result") == "completed"
        and view.get("accepted") is True,
        {k: view.get(k) for k in ("status", "result", "accepted")},
        "run.json",
    )
    in_body = session_sandbox(opened)
    j(
        f"{p}-session-started-body-member",
        len(in_body) == 1 and isinstance(in_body[0], dict),
        in_body,
        "entries.json",
    )
    started = session_sandbox(opened, "facts")
    s0 = started[0] if started else None
    sid = (s0 or {}).get("id") if isinstance(s0, dict) else None
    j(
        f"{p}-session-started",
        len(started) == 1
        and isinstance(s0, dict)
        and bool(sid and SANDBOX_ID.match(sid))
        and s0.get("network") == network
        and s0.get("provider") == provider
        and s0.get("size") == "small"
        and isinstance(sb, dict)
        and s0.get("recipe_hash") == sb.get("recipe_hash"),
        started,
        "entries.json",
    )
    sh = shells(opened)
    commands = cases.SCRIPTS[arm]
    exec_calls = [
        r for r in opened if r["kind"] == "tool_call" and "execute" in json.dumps(r.get("facts"))
    ]
    j(
        f"{p}-shell-entries",
        len(sh) == len(commands)
        and not exec_calls
        and all((x["close_facts"] or {}).get("truncated") is False for x in sh)
        and all((x["open_facts"] or {}).get("sandbox") == sid for x in sh)
        and all((x["open_facts"] or {}).get("timeout_seconds") == 120 for x in sh),
        [{k: x[k] for k in ("open_facts", "close_facts")} for x in sh],
        "entries.json",
    )
    out = {c: (sh[i] if i < len(sh) else {}) for i, c in enumerate(commands)}
    listing = out[cases.LIST].get("output") or ""
    names = seed.get("skill_names", [])
    want_skills = arm != "default"
    j(
        f"{p}-files",
        "/inputs/data" in listing
        and (
            not want_skills
            or all(f"/skills/{n}" in listing and "SKILL.md" in listing for n in names)
        ),
        {"listing_head": listing[:1500], "skills": names},
        "entries.json",
    )
    jq = out[cases.JQ]
    j(
        f"{p}-jq",
        (jq.get("close_facts") or {}).get("exit_code") == 0
        and (jq.get("output") or "").strip() == "10",
        jq,
        "entries.json",
    )
    context = "\n".join(
        r.get("text") or "" for r in opened if r["kind"] in ("message", "plan_delivered")
    )
    wanted = ["File data: /inputs/data/", "Input topic:\n" + cases.TOPIC]
    if arm != "default":
        wanted.append("Reference guide: ")
    j(
        f"{p}-context",
        all(w in context for w in wanted),
        {w: w in context for w in wanted},
        "entries.json",
    )
    # Not an expected.json row: the CLI's own output, before the package's status line.
    j.note(f"{p}-jq-first-line", (jq.get("output") or "").split("\n", 1)[0] == "10")
    ident = out[cases.IDENTITY].get("output") or ""
    j(
        f"{p}-identity",
        "10001" in ident.split() and "/workspace" in ident,
        ident[:200],
        "entries.json",
    )
    if arm in ("locked", "default"):
        if arm == "locked":
            probe = out[cases.LOCKED_PROBE]
            j(
                f"{p}9-no-network",
                (probe.get("close_facts") or {}).get("exit_code") not in (0, None)
                and re.search(
                    r"resolv|name resolution|Name or service not known|nodename",
                    probe.get("output") or "",
                    re.IGNORECASE,
                )
                is not None,
                probe,
                "entries.json",
            )
        j(
            f"{p}-no-proxy",
            "HTTPS_PROXY=" not in ident and "HTTP_PROXY=" not in ident,
            "env",
            "entries.json",
        )
        j(f"{p}-no-exit-events", not any(events.values()), events, "exit-events.json")
    if arm == "networked":
        keyed = out[cases.KEYED]
        j(
            "N6-keyed-200",
            (keyed.get("close_facts") or {}).get("exit_code") == 0
            and (keyed.get("output") or "").strip() == "200",
            keyed,
            "entries.json",
        )
        ung = out[cases.UNGRANTED]
        j(
            "N7-ungranted",
            (ung.get("close_facts") or {}).get("exit_code") not in (0, None)
            and "403" in (ung.get("output") or "")
            and "host_not_granted" in (ung.get("output") or ""),
            ung,
            "entries.json",
        )
        ev_rows = events.get(sid, [])
        tav = seed["secret_names"]["tavily"]
        keyed_rows = [
            e
            for e in ev_rows
            if e["host"] == "api.tavily.com"
            and e["outcome"] == "keyed"
            and list(e["secrets"]) == [tav]
            and e["fixture"] is False
        ]
        refused = [
            e
            for e in ev_rows
            if e["host"] == "example.com"
            and e["outcome"] == "host_not_granted"
            and list(e["secrets"]) == []
        ]
        others = [e for e in ev_rows if e not in keyed_rows and e not in refused]
        j(
            "N8-exit-events",
            len(keyed_rows) >= 1 and len(refused) == 1 and not others,
            ev_rows,
            "exit-events.json",
        )
        j(
            "N9-env",
            "HTTPS_PROXY=" in ident
            and "SSL_CERT_FILE=/etc/mc-exit/bundle.pem" in ident
            and f"MC_GRANTED_SECRETS={tav}" in ident,
            "env lines",
            "entries.json",
        )
    if arm == "langsmith":
        get = out[cases.PLAIN_GET]
        j(
            "S3-get",
            re.fullmatch(r"\d{3}", (get.get("output") or "").strip()) is not None,
            get,
            "entries.json",
        )
        j("S6-no-exit-events", not any(events.values()), events, "exit-events.json")
    j(
        f"{p}-report",
        report == cases.REPORTS[arm].encode(),
        report.decode("utf-8", "replace"),
        "output.json",
    )
    rows_for = [s for s in sboxes if s["id"] == sid]
    j(
        f"{p}-row-released",
        len(rows_for) == 1
        and rows_for[0]["state"] == "released"
        and rows_for[0]["released_at"] is not None,
        rows_for,
        "sandbox-rows.json",
    )
    after = engine_snapshot()
    j(
        f"{p}-engine-clean",
        sid is not None
        and sid not in after["containers"]
        and f"mc-net-{sid}" not in after["networks"]
        and not [c for c in after["containers"] if c.startswith("mc-prepare-")],
        {"before": before, "after": after},
        "engine.json",
    )
    if network == "locked" and provider == "docker":
        created = docker(
            "events",
            "--since",
            str(int(j.start.timestamp())),
            "--until",
            str(int(time.time())),
            "--filter",
            "type=network",
            "--filter",
            "event=create",
            "--format",
            "{{.Actor.Attributes.name}}",
        )
        j(
            f"{p}-never-networked",
            sid is not None and f"mc-net-{sid}" not in created.split(),
            created,
            "engine.json",
        )
    return sid


def run_arm(args, seed, arm_name):
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    markers = Markers(seed)
    ev = Evidence(args.runs / arm_name / stamp, markers)
    api = Api(ev)
    j = Judge(ev, arm_name)
    manifests = cases.manifests(seed)
    before = engine_snapshot()
    ev.save("engine-before.json", before)
    script = {
        "docker-locked": "locked",
        "docker-networked": "networked",
        "langsmith-networked": "langsmith",
        "default-sandbox": "default",
    }.get(arm_name)
    stage = "plain" if arm_name == "default-sandbox" else "proof"
    if arm_name == "daytona-locked":
        script = "locked"
    provider = {
        "daytona-locked": "daytona",
        "default-sandbox": args.default_provider,
        "owner-example-daytona": "daytona",
    }.get(arm_name)
    recipe = seed["recipes"]["default"]
    try:
        if arm_name == "langsmith-networked":
            table = (
                ROOT
                / "src/mission_control/domain/sandbox/table_data/sandbox_providers/langsmith.yaml"
            )
            cells = (
                yaml.safe_load(table.read_text(encoding="utf-8"))["cells"] if table.exists() else {}
            )
            state = (cells.get("network_allow_list") or {}).get("proof_state")
            ev.save("langsmith-table.json", cells)
            if state != "qualified":
                composed = api.act("workflow_compose", {}, manifests[arm_name])
                checked = composed.get("check") or composed.get("validate") or {}
                ev.save("check.json", checked)
                found = [(r.get("code"), r.get("reason")) for r in checked.get("refusals", [])]
                ok = ("SANDBOX_ABILITY_NOT_QUALIFIED", "network_allow_list") in found
                j("S0", ok, found, "check.json")
                return j.done(
                    {
                        "row_state": "not_built" if ok else "fail",
                        "why": "langsmith network_allow_list is " + str(state),
                    }
                )
        if args.verify_run:
            # Judge a run already launched by this driver (its own receipts are in its folder).
            run_id = args.verify_run
            plan = api.read("launch_plan", {"run_id": run_id})
            view = api.read("run_show", {"run_id": run_id})
            ev.save("plan.json", plan)
            ev.save("run.json", {"run_show": view, "verified_after_the_fact": True})
            start_at = datetime.fromisoformat(view["started_at"].replace("Z", "+00:00"))
        elif arm_name in ("owner-example", "owner-example-daytona"):
            profile, manifest = cases.research_manifest(seed, provider or "docker")
            if profile["body"] is not None:
                api.tool("catalog_put", {"document": cases.item_yaml(profile)})
            run_id, plan, view, start_at = launch(api, ev, manifest, {}, 1800)
        else:
            run_id, plan, view, start_at = launch(
                api, ev, manifests[arm_name], cases.INPUTS, 900 if "live" in arm_name else 600
            )
        j.start = start_at
        opened, cfg, sboxes, events = collect(
            api, ev, run_id, "research" if arm_name.startswith("owner-example") else stage
        )
        try:
            revision, report = read_output(
                api, run_id, "research" if arm_name.startswith("owner-example") else stage, "report"
            )
            ev.save(
                "output.json", {"revision": revision, "text": report.decode("utf-8", "replace")}
            )
        except Divergence as error:
            revision, report = None, b""
            ev.save("output.json", {"error": str(error)})
        if script:
            judge_proof(
                j, script, plan, view, opened, cfg, sboxes, events, report, recipe, seed, before,
                provider,
            )  # fmt: skip
        else:
            judge_live(j, arm_name, plan, view, opened, sboxes, events, report, seed, provider)
        if provider == "daytona":
            judge_daytona(j, sboxes)
        usage = [r.get("facts") for r in opened if r["kind"] == "model_call"]
        ev.save("usage.json", usage)
    except Divergence as error:
        j.block(arm_name + "-launch", str(error))
    finally:
        after = engine_snapshot()
        ev.save("engine-after.json", after)
        if markers.found:
            j("marker-nowhere", False, markers.found)
        else:
            j("marker-nowhere", True, "absent from every saved receipt and reply")
        api.client.http.close()
    return j.done({"folder": str(ev.folder)})


def judge_live(j, arm, plan, view, opened, sboxes, events, report, seed, provider=None):
    leaves = leaves_text(plan)
    j(
        "V1/W1-plan",
        f"sandbox of `{provider or 'docker'}`" in leaves
        and seed["secret_names"]["openai"] in leaves,
        "plan leaves",
        "plan.json",
    )
    j(
        "V2/W2-run",
        view["status"] == "ended"
        and view.get("result") == "completed"
        and view.get("accepted") is True,
        {k: view.get(k) for k in ("status", "result", "accepted")},
        "run.json",
    )
    sh = shells(opened)
    started = session_sandbox(opened, "facts")
    j(
        "V3/W3-shell",
        len(sh) >= 1
        and all(isinstance(s, dict) and s.get("network") == "networked" for s in started),
        {"shells": len(sh), "started": started},
        "entries.json",
    )
    flat = [e for rows in events.values() for e in rows]
    granted = {
        "api.tavily.com",
        "api.firecrawl.dev",
        *seed.get("research", {}).get("browse_hosts", []),
    }
    bad = [
        e
        for e in flat
        if e["host"] in granted
        and e["outcome"] != "keyed"
        and e["host"] in ("api.tavily.com", "api.firecrawl.dev")
    ]
    j("V4/W5-exit", not bad, flat, "exit-events.json")
    text = report.decode("utf-8", "replace")
    if arm == "docker-networked-live":
        j("V5-report", "10" in text and len(text) > 0, text[:400], "output.json")
    else:
        j(
            "W2-report",
            len(text) > 200 and re.search(r"https?://", text) is not None,
            text[:400],
            "output.json",
        )
        j(
            "W3-browser",
            any(
                "agent-browser" in (x.get("command") or "")
                and any(w in (x.get("command") or "") for w in (" open ", " snapshot"))
                and (x.get("close_facts") or {}).get("exit_code") == 0
                for x in sh
            ),
            [x.get("command") for x in sh][:40],
            "entries.json",
        )
    after = engine_snapshot()
    ids = [s["id"] for s in sboxes]
    j(
        "V7/W6-clean",
        all(s["state"] == "released" for s in sboxes)
        and not any(i in after["containers"] or f"mc-net-{i}" in after["networks"] for i in ids),
        {"rows": [(s["id"], s["state"]) for s in sboxes], "after": after},
        "engine.json",
    )


def judge_daytona(j, sboxes):
    """Read back from Daytona itself (the owner's key, as the person): every sandbox row of the
    run names a Daytona sandbox that no longer lives there."""
    from tools.fixtures.graph.cp1_sandbox.daytona_reads import live_names

    names = live_names(read_env_file(ROOT / ".env")["MC_DAYTONA_API_KEY"])
    ids = [s["id"] for s in sboxes if s.get("provider") == "daytona"]
    j(
        "Y-deleted-on-daytona",
        bool(ids) and not any(i in names for i in ids),
        {"rows": ids, "still_on_daytona": [i for i in ids if i in names]},
        "sandbox-rows.json",
    )


# ----------------------------------------------------------------------------- provision, negatives


def provision(args, seed):
    markers = Markers(seed)
    ev = Evidence(args.runs / "provision" / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ"), markers)
    api = Api(ev)
    j = Judge(ev, "provision")
    env = read_env_file(ROOT / ".env")
    try:
        if args.skip_secrets:
            raise LookupError("the secret store is not integrated (MCB-28)")
        for key, var in SECRET_ENV.items():
            name = seed["secret_names"].get(key, f"{key}_api_key")
            words = ["access", "secret", "put", "--name", name]
            for host in SECRET_HOSTS[key]:
                words += ["--hosts", host]
            code, envelope = missionctl(*words, value=env[var])
            ev.save(
                f"missionctl-access_secret_put-{name}.json", {"exit": code, "envelope": envelope}
            )
            reply = envelope.get("reply") or {}
            j(
                f"P1-{name}",
                reply.get("name") == name and reply.get("hosts") == SECRET_HOSTS[key],
                reply,
            )
        spare = f"{cases.PREFIX}_spare"
        code, envelope = missionctl(
            "access",
            "secret",
            "put",
            "--name",
            spare,
            "--hosts",
            "api.tavily.com",
            value="cp1r-spare-marker-0001",
        )
        ev.save("missionctl-access_secret_put-spare.json", {"exit": code, "envelope": envelope})
        api.act("access_secret_archive", {"name": spare})
        listed = api.read("access_secret_list", {"limit": 100})
        rows = {r["name"]: r for r in listed.get("secrets", [])}
        j(
            "P2",
            all(
                rows.get(seed["secret_names"].get(k, f"{k}_api_key"), {}).get("state") == "active"
                for k in SECRET_ENV
            )
            and rows.get(spare, {}).get("state") == "archived"
            and not any("value" in r for r in rows.values()),
            listed,
        )
        api.act("access_host_ceiling_set", {"hosts": CEILING})
        shown = api.read("access_host_ceiling_show", {})
        j("P3", shown.get("hosts") == CEILING, shown)
    except (Divergence, LookupError) as error:
        for pid in ("P1", "P2", "P3"):
            j.waits(pid, "blocked_on_A", str(error))
    try:
        for item in cases.items(seed):
            reply = api.tool("catalog_put", {"document": cases.item_yaml(item)})
            j(f"put-{item['ref']}", bool(reply.get("ref")), reply)
        for ref in [
            *seed["skills"].values(),
            *seed["mcp_servers"].values(),
            *seed["models"].values(),
        ]:
            shown = api.tool("catalog_show", {"ref": ref})
            j(f"seed-{ref}", bool(shown), {"ref": ref, "admitted": shown.get("admitted")})
    except Divergence as error:
        j.block("provision", str(error))
    j("P4", not markers.found, markers.found or "absent")
    api.client.http.close()
    return j.done({"folder": str(ev.folder)})


EXPECTED_FINDINGS = {
    "X1-ungranted-secret": [("SECRET_NOT_GRANTABLE", "unknown")],
    "X2-host-beyond-ceiling": [("HOST_NOT_GRANTABLE", "ceiling")],
    "X3-unqualified-cell": [("SANDBOX_ABILITY_NOT_QUALIFIED", "locked_network")],
    "X4a-unknown-recipe-profile": [("NAME_NOT_FOUND", None)],
    "X4b-unknown-recipe-named": [("NAME_NOT_FOUND", None)],
    "X5-archived-secret": [("SECRET_NOT_GRANTABLE", "archived")],
    "X6-host-outside-secret": [("SECRET_NOT_GRANTABLE", "host_outside_secret")],
    "X7-locked-with-grants": [("SANDBOX_INVALID", "locked_with_grants")],
    "X8-keys-outside-langsmith": [
        ("SANDBOX_ABILITY_NOT_QUALIFIED", "network_allow_list"),
        ("SANDBOX_ABILITY_ABSENT", "keys_outside"),
    ],
}


def negatives(args, seed):
    markers = Markers(seed)
    ev = Evidence(args.runs / "negatives" / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ"), markers)
    api = Api(ev)
    j = Judge(ev, "negatives")
    drafts = {
        k: v
        for k, v in cases.manifests(seed).items()
        if k.startswith("X") and (not args.only or any(k.startswith(o) for o in args.only))
    }
    for name, body in drafts.items():
        before = engine_snapshot()
        rows_before = db(SQL["sandbox_count"])[0]["n"]
        ev.raw(name + ".yaml", body)
        status, env = api.raw("acts", "workflow_compose", {}, body)
        composed = env.get("reply") or {}
        # The check's result is the compose reply's `check`, null when validate refused.
        reply = composed.get("check") or composed.get("validate") or {}
        found = [
            (r.get("code"), r.get("reason"))
            for r in (reply.get("refusals") or env.get("refusals") or [])
        ]
        ev.save(name + "-check.json", {"status": status, "envelope": env})
        wanted = EXPECTED_FINDINGS[name]
        hit = any(
            code == c and (reason is None or reason == r)
            for code, reason in wanted
            for c, r in found
        )
        j(name + "-check", composed.get("outcome") != "passed" and hit, found, name + "-check.json")
        fields = {
            "workflow_id": reply.get("workflow_id"),
            "lock_hash": (reply.get("lock") or {}).get("hash"),
            "inputs": cases.INPUTS,
        }
        s_status, s_env = api.raw("acts", "launch_submit", fields, body)
        run = (s_env.get("reply") or {}).get("run_id")
        after = engine_snapshot()
        rows_after = db(SQL["sandbox_count"])[0]["n"]
        j(
            name + "-zero",
            run is None
            and rows_after == rows_before
            and sandbox_containers(after["containers"]) == sandbox_containers(before["containers"])
            and after["networks"] == before["networks"],
            {"submit_status": s_status, "run_id": run, "rows": [rows_before, rows_after]},
        )
    j("X-marker", not markers.found, markers.found or "absent")
    api.client.http.close()
    return j.done({"folder": str(ev.folder)})


def sandboxes(args, seed):
    """FV-D263 over RS-1 runs: every agent session in a sandbox, every row released."""
    markers = Markers(seed)
    ev = Evidence(args.runs / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ"), markers)
    api = Api(None)
    j = Judge(ev, "sandboxes")
    after = engine_snapshot()
    for run_id in args.run_ids:
        rows = entries(api, run_id)
        started = [r for r in rows if r["kind"] == "session_started"]
        for r in started:
            if r.get("body"):
                r["text"] = open_body(api, run_id, r["address"])
        members = session_sandbox(started)
        sboxes = sandbox_rows(run_id)
        ev.save(f"{run_id}.json", {"session_sandbox": members, "sandbox_rows": sboxes})
        j(
            f"R5-{run_id}",
            bool(members)
            and all(isinstance(m, dict) and SANDBOX_ID.match(m.get("id", "")) for m in members)
            and len(sboxes) >= len(members)
            and all(s["state"] == "released" for s in sboxes)
            and not any(s["id"] in after["containers"] for s in sboxes),
            {"sessions": len(members), "rows": [(s["id"], s["state"]) for s in sboxes]},
            f"{run_id}.json",
        )
    api.client.http.close()
    return j.done({"folder": str(ev.folder)})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["provision", "run", "negatives", "sandboxes"])
    parser.add_argument("--run-ids", nargs="*", default=[], help="sandboxes: the runs to read")
    parser.add_argument("--runs", type=Path, required=True)
    parser.add_argument("--seed-refs", type=Path, required=True)
    parser.add_argument("--arm")
    parser.add_argument("--default-provider", default="docker")
    parser.add_argument("--verify-run", help="run: judge this run instead of launching one")
    parser.add_argument("--skip-secrets", action="store_true", help="provision without MCB-28")
    parser.add_argument("--only", nargs="*", help="negatives: draft name prefixes to run")
    args = parser.parse_args()
    seed = json.loads(args.seed_refs.read_text(encoding="utf-8"))
    if args.action == "provision":
        result = provision(args, seed)
    elif args.action == "negatives":
        result = negatives(args, seed)
    elif args.action == "sandboxes":
        result = sandboxes(args, seed)
    else:
        result = run_arm(args, seed, args.arm)
    print(
        json.dumps(
            {
                "first_divergence": result.get("first_divergence"),
                "rows": [(r["id"], r["state"]) for r in result["rows"]],
                "folder": result.get("folder"),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
