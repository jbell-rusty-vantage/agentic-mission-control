"""Defect: the offline review includes private bodies or untrusted markup."""

import base64
import hashlib
from html.parser import HTMLParser

from tools.record.run_review import RunReview, access, output_link
from tools.record.run_timeline import Timeline


class Tags(HTMLParser):
    def __init__(self):
        super().__init__()
        self.names = []
        self.links = []

    def handle_starttag(self, tag, attrs):
        self.names.append(tag)
        if tag == "a":
            self.links.append(dict(attrs)["href"])


def test_untrusted_text_does_not_create_markup_or_actions():
    review = RunReview()
    review.observe(
        {
            "kind": "fault",
            "state": "closed",
            "position": 4,
            "address": "a/attempt:1/session:1/entry:4",
            "facts": {"code": "REFUSED", "reason": "never-show"},
        }
    )
    start = "2026-12-13T10:00:00Z"
    end = "2026-12-13T10:00:04Z"
    rows = [
        {"address": "a", "status": "accepted", "admitted_at": start, "settled_at": end},
        {
            "address": "b",
            "status": "accepted",
            "admitted_at": end,
            "settled_at": "2026-12-13T10:00:06Z",
        },
    ]
    index = review.index({"started_at": start, "ended_at": end}, rows, Timeline("r"))
    assert index["peakAdmitted"] == 1
    doc = review.render(
        {
            "run_id": "r",
            "objective": "</h1><img src=x>%%@events%%",
            "usage": {},
            "entries_read": 1,
            "position_at_start": 8,
            "continuity": index,
            "transfers": [],
            "openings": [],
            "outputs": [],
            "run": {"status": "ended", "result": "completed"},
        }
    ).decode()
    tags = Tags()
    tags.feed(doc)
    assert tags.links == ["transcript.md", "receipt.json"]
    assert tags.names.count("script") == 1 and tags.names.count("details") == 2
    assert "img" not in tags.names and "%%@events%%" in doc
    assert "REFUSED" in doc and "never-show" not in doc
    script = doc.split("<script>")[1].split("</script>")[0]
    assert base64.b64encode(hashlib.sha256(script.encode()).digest()).decode() in doc
    assert "href" not in output_link(
        {"file": "outputs/../a", "name": "a", "position": 4, "matches": True}
    )


def test_references_match_exact_bytes_and_reject_holes():
    item = {
        "recipient": "a",
        "binding": "src",
        "placement": "reference",
        "revision_id": "r",
        "position": 4,
        "plan": "p",
        "delivered_hash": "h",
        "delivered_bytes": 10,
    }

    def observation(offset, size):
        return {
            **item,
            "position": 6,
            "plan_hash": "p",
            "hash": "h",
            "page": {"size": 10, "offset": offset, "returned": size},
        }

    reads = [observation(6, 4), observation(0, 4)]
    assert access(item, reads) == "gap at byte 4"
    for key in ("revision_id", "recipient", "plan_hash", "hash", "binding", "placement"):
        assert access(item, [{**observation(0, 10), key: "other"}]) == "no opening recorded"
    assert access(item, [*reads, observation(2, 6)]) == "complete · 3 pages"
    assert access(item, [observation(0, 11)]) == "invalid page bounds"
