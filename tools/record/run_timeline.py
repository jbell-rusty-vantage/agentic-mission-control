"""A disposable projection of the authorized run_feed suffix, resumable during a watch."""

from dataclasses import dataclass, field


@dataclass
class Timeline:
    """One run, one caller. Never cache entry bodies or reuse a projection across callers."""

    run_id: str
    cursor: str | None = None
    events: list[tuple[int, str]] = field(default_factory=list)
    transitions: int = 0
    through: int = 0

    def refresh(self, read):
        def page(cursor):
            request = {"run_id": self.run_id, "limit": 100}
            if cursor:
                request["cursor"] = cursor
            reply = read("run_feed", request)["receipt"]
            if reply["state"] == "unknown_cursor":
                raise ValueError("This caller cannot resume the previous timeline")
            if reply.get("run_id") != self.run_id or reply.get("prefix") != "":
                raise ValueError("Run timeline scope changed")
            return reply

        if self.cursor is None:
            snapshot = page(None)
            self.cursor = snapshot.get("history_cursor")
            if not self.cursor:
                return None  # Servers before the history cursor offer snapshots only.

        target = None
        seen = set()
        while True:
            if self.cursor in seen:
                raise ValueError("Timeline cursor did not advance")
            seen.add(self.cursor)
            change = page(self.cursor)
            high = change["high_water"]
            if change["state"] != "changes" or high < self.through:
                raise ValueError("Run timeline moved backwards")
            if target is None:
                target = high  # A live run may continue writing during this read.
            entries = 0
            events = []
            position = self.through
            for row in change["items"]:
                if not position < row["position"] <= high:
                    raise ValueError("Timeline changes must advance within the watermark")
                position = row["position"]
                if row["type"] == "event":
                    events.append((position, event_text(row)))
                elif row["type"] in {"entry.opened", "entry.closed"}:
                    entries += 1
                else:
                    raise ValueError("Unknown timeline change")
            if change["more"] and (not change["items"] or change["cursor"] in seen):
                raise ValueError("Incomplete timeline page")
            self.cursor = change["cursor"]
            self.through = position if change["more"] else high
            self.events.extend(events)
            self.transitions += entries
            if self.through >= target:
                return self

    def lines(self):
        yield "## Mission timeline"
        yield (
            f"Through position {self.through} · {len(self.events)} lifecycle events · "
            f"{self.transitions} entry changes. The record below reconciles each entry once."
        )
        yield "\n".join(f"- {position} · {text}" for position, text in self.events)


def event_text(row):
    parts = [row["kind"].replace(".", " ").replace("_", " ")]
    if row.get("command"):
        parts.append(row["command"])
    if row.get("address"):
        parts.append(f"`{row['address']}`")
    for key in ("attempt", "generation", "exchange"):
        if row.get(key):
            parts.append(f"{key} {row[key]}")
    if row.get("plan_hash"):
        parts.append(f"`{row['plan_hash']}`")
    return " · ".join(parts)
