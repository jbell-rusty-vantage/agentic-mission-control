"""Build an offline run index during the transcript's authorized entry scan."""

import base64
import hashlib
import re
from collections import Counter, defaultdict
from datetime import datetime
from html import escape
from pathlib import Path
from urllib.parse import quote

from tools.record.run_timeline import Timeline

TIMES = (
    "ready_at",
    "admitted_at",
    "session_started_at",
    "first_model_call_at",
    "settled_at",
    "decided_at",
)
UNIT_FIELDS = (
    "address",
    "kind",
    "status",
    "attempt",
    "parent_address",
    "held",
    "wait_reason",
    "wait_detail",
    "reason",
    "settlement",
    *TIMES,
)
SIGNALS = {
    "fault",
    "output_refused",
    "session_started",
    "session_ended",
    "command_applied",
    "command_claimed",
    "control_applied",
    "input_opened",
    "output_submitted",
}


def stamp(value):
    return datetime.fromisoformat(value).timestamp() if value else None


def elapsed(left, right):
    if left is None or right is None:
        return None
    return round(right - left, 3)


def seconds(value):
    return "—" if value is None else f"{value:,.2f}s"


def safe(value):
    return escape(str(value) if value is not None else "—", quote=True)


def unit_of(session):
    return session.split("/attempt:", 1)[0]


def output_link(output):
    path = output["file"]
    label = f"{safe(output['name'])} · {output['position']}"
    if not output["matches"]:
        return f'<span class="warn">{label} · digest mismatch</span>'
    if not path.startswith("outputs/") or "\\" in path or ".." in path.split("/"):
        return label
    return f'<a download href="{quote(path, safe="/")}">{label}</a>'


def access(item, openings):
    """Count only observations for this plan, recipient, selected bytes and binding."""
    placement = item["placement"]
    if placement in {"inline", "absent"}:
        return placement
    reads = [
        o
        for o in openings
        if (
            o["recipient"] == item["recipient"]
            and o["binding"] == item["binding"]
            and o["plan_hash"] == item["plan"]
            and o["revision_id"] == item["revision_id"]
            and o["hash"] == item["delivered_hash"]
            and o["placement"] == placement
            and o["position"] > item["position"]
        )
    ]
    if not reads:
        return "no opening recorded"
    if placement != "reference":
        return f"opened × {len(reads)}"
    size = item["delivered_bytes"]
    pages = [o["page"] for o in reads if isinstance(o.get("page"), dict)]
    if not pages:
        return "opened · extent unknown"
    through = 0
    for page in sorted(pages, key=lambda p: p["offset"]):
        start, end = page["offset"], page["offset"] + page["returned"]
        if not (page["size"] == size and 0 <= start <= end <= size):
            return "invalid page bounds"
        if start > through:
            break
        through = max(through, end)
    if through == size:
        return f"complete · {len(pages)} pages"
    return f"gap at byte {through}"


class RunReview:
    """No bodies, prompts, errors containing provider text, point handles or response fragments."""

    def __init__(self):
        self.counts = Counter()
        self.sessions = {}
        self.latest = None

    def observe(self, row):
        kind = row["kind"]
        self.counts[kind] += 1
        self.latest = row.get("time") or self.latest
        if kind not in SIGNALS and kind != "model_call":
            return
        key = row["address"].rsplit("/entry:", 1)[0]
        session = self.sessions.setdefault(
            key,
            {
                "recipient": key,
                "calls": 0,
                "input": 0,
                "cached": 0,
                "output": 0,
                "signals": [],
            },
        )
        facts = row.get("facts") or {}
        if kind == "model_call":
            session["calls"] += 1
            for short, field in (
                ("input", "input_tokens"),
                ("cached", "cache_read_tokens"),
                ("output", "output_tokens"),
            ):
                if type(facts.get(field)) is int:
                    session[short] += facts[field]
        else:
            signal = {
                "position": row["position"],
                "time": row.get("time"),
                "kind": kind,
                "state": row["state"],
            }
            for field in ("code", "name", "settlement", "gap_count"):
                if field in facts:
                    signal[field] = facts[field]
            session["signals"].append(signal)

    def index(self, run, units, timeline: Timeline | None):
        start = stamp(run.get("started_at"))
        end = stamp(run.get("ended_at") or self.latest)
        events = []
        timers = []
        for source in units:
            row = {k: source.get(k) for k in UNIT_FIELDS}
            admitted = stamp(row["admitted_at"])
            settled = stamp(row["settled_at"])
            row.update(
                offset=elapsed(start, admitted),
                seconds=elapsed(admitted, settled),
                waitSeconds=elapsed(stamp(row["ready_at"]), admitted),
                firstCallSeconds=elapsed(admitted, stamp(row["first_model_call_at"])),
            )
            timers.append(row)
            if admitted is not None and (settled is None or settled > admitted):
                events.append((admitted, 1))
                if settled is not None:
                    events.append((settled, -1))
        peak = current = 0
        for _, delta in sorted(events):
            current += delta
            peak = max(peak, current)
        return {
            "version": 1,
            "units": timers,
            "peakAdmitted": peak,
            "seconds": elapsed(start, end),
            "kinds": dict(self.counts),
            "sessions": list(self.sessions.values()),
            "through": timeline.through if timeline else None,
            "events": [list(e) for e in timeline.events] if timeline else [],
        }

    @staticmethod
    def render(record):
        index = record["continuity"]
        units = sorted(
            index["units"], key=lambda u: (u["offset"] is None, u["offset"] or 0, u["address"])
        )
        grouped = defaultdict(lambda: defaultdict(list))
        for session in index["sessions"]:
            grouped[unit_of(session["recipient"])]["sessions"].append(session)
        for item in record["transfers"]:
            grouped[unit_of(item["recipient"])]["inputs"].append(item)
        for item in record["openings"]:
            grouped[unit_of(item["recipient"])]["openings"].append(item)
        for output in record["outputs"]:
            grouped[output["unit"]]["outputs"].append(output)
        values = {
            "run": safe(record["run_id"]),
            "objective": safe(record["objective"]),
            "position": safe(record["position_at_start"]),
            "through": safe(index["through"]),
            "result": safe(record["run"]["result"] or record["run"]["status"]),
            "units": str(len(units)),
            "peak": str(index["peakAdmitted"]),
            "duration": seconds(index["seconds"]),
            "entries": str(record["entries_read"]),
            "calls": str(record["usage"].get("model_calls", 0)),
            "attention": str(sum(needs_attention(u, grouped[u["address"]]) for u in units)),
            "stages": "".join(
                stage_html(u, grouped[u["address"]], index["seconds"]) for u in units
            ),
            "events": "".join(f"<li><b>{p}</b> {safe(t)}</li>" for p, t in index["events"]),
        }
        template = Path(__file__).with_name("run_review.html").read_text(encoding="utf-8")
        script = template.split("<script>")[1].split("</script>")[0]
        values["script_hash"] = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
        # Substitute once so markers within user-authored text are never interpreted.
        return re.sub(r"%%@([a-z_]+)%%", lambda m: values[m[1]], template).encode()


def signals(items):
    for session in items["sessions"]:
        yield from session["signals"]


def needs_attention(unit, items):
    return bool(
        unit["status"] != "accepted"
        or (unit.get("attempt") or 0) > 1
        or any(s["kind"] in {"fault", "output_refused"} for s in signals(items))
    )


def stage_html(unit, items, duration):
    name = unit["address"]
    scale = max(0.001, duration or 0)
    left = max(0, min(100, 100 * (unit["offset"] or 0) / scale))
    width = max(0, min(100 - left, 100 * (unit["seconds"] or 0) / scale))
    if unit["seconds"] is None and unit["status"] == "running":
        width = 100 - left
    issues = needs_attention(unit, items)
    sessions = items["sessions"]
    calls = sum(s["calls"] for s in sessions)
    state = safe(unit["status"])
    bar = (
        ""
        if unit["offset"] is None
        else f'<span style="left:{left:.4f}%;width:{width:.4f}%"></span>'
    )
    problem = " ".join(safe(unit[k]) for k in ("reason", "wait_reason", "wait_detail") if unit[k])
    detail = [
        f'<details data-issue="{int(issues)}"><summary><span class="name">{safe(name)}</span>',
        f'<span class="state">{state}</span><span class="bar">{bar}</span>',
        f"<span>{seconds(unit['seconds'])}</span><span>{calls}</span></summary><section>",
        f"<p>{safe(unit['kind'])} · attempt {safe(unit['attempt'])} · {problem or state}</p>",
        f"<p>Ready to admission {seconds(unit['waitSeconds'])} · admission to first call "
        f"{seconds(unit['firstCallSeconds'])} · start offset {seconds(unit['offset'])}</p>",
    ]
    for s in sessions:
        detail.append(
            f"<h3>{safe(s['recipient'])}</h3><p>{s['calls']} calls · {s['input']:,} input "
            f"({s['cached']:,} cached) · {s['output']:,} output tokens</p>"
        )
        for signal in s["signals"]:
            code = signal.get("code") or signal.get("settlement") or signal.get("name")
            detail.append(
                f'<span class="signal">{signal["position"]} · {safe(signal["kind"])} '
                f"{safe(code or '')}</span>"
            )
    if items["inputs"]:
        detail.append("<h3>Delivered context</h3>")
    for i in items["inputs"]:
        status = access(i, items["openings"])
        needs = i["needs"] or {}
        guard = needs.get("registered_by")
        detail.append(
            f"<p><b>{safe(i['binding'])}</b> ← {safe(i['source'])}.{safe(i['output'])} "
            f"· {safe(i['placement'])} · {safe(status)} · {safe(i['delivered_bytes'])} bytes"
        )
        if guard:
            detail.append(f" · registration required via {safe(guard)}")
        detail.append(
            f"<br><small>{safe(i['recipient'])} · position {i['position']} · revision "
            f"{safe(i['revision_id'])}<br>{safe(i['delivered_hash'])}</small></p>"
        )
    if items["outputs"]:
        detail.append(
            "<h3>Recorded outputs</h3>" + " ".join(output_link(o) for o in items["outputs"])
        )
    detail.append("</section></details>")
    return "".join(detail)
