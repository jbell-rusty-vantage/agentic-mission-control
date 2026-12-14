"""Run: inspect a run. READS ONLY.

Registry and documentation tools read these specs and renderers.

The question this domain answers: "What is this run doing, and what has it produced?" Nothing here
changes a run, so any permitted agent may call it freely and retry it safely. Every read is
bounded and says how much it left out.

  run_show         one run's status, position, unit counts and publications
  run_units        its units (stages and their attempts), in pages
  run_feed         a snapshot, then ordered changes since a cursor (also pushed over Socket.IO)
  run_subscription versioned visible changes at a scoped cutoff
  run_entries      the record: what each session did, in pages within a budget
  run_entry        one entry's body, a slice at a time
  run_output       one exact revision of an output: custody, checks, decision
  run_output_body  that revision's bytes, a slice at a time
  run_hold         a person's read of the hold a stage placed on them
  run_round        a person's read of the revisions frozen in a review round
  run_spend        a person's read of the run's budget and priced usage

Changing a run is the `control` domain.
"""

from collections.abc import Mapping

from mission_control.application.engine.run_reads import (
    ListUnitsReply,
    ListUnitsRequest,
    ShowRunReply,
    ShowRunRequest,
)
from mission_control.application.engine.steering import CommandReply, MoneyLookup
from mission_control.application.engine.task_rounds import PacketReply, PacketRequest
from mission_control.application.record.entry_reads import (
    ChoiceReply,
    ListEntriesReply,
    ListEntriesRequest,
    OpenReply,
    OpenRequest,
    OutputBodyReply,
    OutputBodyRequest,
    RevisionReply,
    RevisionRequest,
    StageHoldRequest,
)
from mission_control.application.record.record_stream import (
    FeedRequest,
    RecordReply,
    SubscriptionRequest,
)
from mission_control.domain.json_value import JsonValue
from mission_control.domain.record.entry_address import MAX_READ_ADDRESS
from mission_control.domain.surface.constraints import (
    ADDRESS_CHARS,
    POSITION,
    POSITIVE_INT32,
    Length,
    Range,
)
from mission_control.domain.surface.edge_types import PrincipalKind, Surface
from mission_control.domain.surface.operation_spec import (
    Example,
    OperationSpec,
    Paging,
    Rendered,
)
from mission_control.domain.surface.receipt_render import make_receipt_renderer

FEATURES = ("mc.observe-explain",)
EVERYWHERE: frozenset[Surface] = frozenset({"api", "cli", "mcp"})
PEOPLE_AND_AGENTS: frozenset[PrincipalKind] = frozenset({"person", "agent"})
PERSON: frozenset[PrincipalKind] = frozenset({"person"})
RUN = ("run", "run_id")
RUN_ID = "0b6f2c1e-58a4-4f2b-9d53-0f6f3c1f7a10"
RUN_NOTE = "The run, as launch_submit returned it."
# The record store returns no changes for a feed limit outside 1 to 100.
FEED_LIMIT_MAX = 100
# One slice of an output body: at most 64 KiB of characters per read.
BODY_SLICE_MAX = 65_536
# A unit's address: 1 to 900 characters.
ADDRESS = Length(1, ADDRESS_CHARS)
# A read address in the record goes below a unit to an attempt, a session or an entry, so it may be
# longer than a unit's; a prefix or a list's address may also be empty, for the whole run.
READ_ADDRESS = Length(1, MAX_READ_ADDRESS)
READ_ADDRESS_OR_RUN = Length(0, MAX_READ_ADDRESS)


# Keep reply previews short enough to scan without opening the full JSON.
SESSION_NAMES_SHOWN = 6
ENTRY_LINES_SHOWN = 20
DETAILS_SHOWN = 10
PACKET_VALUE_LENGTH = 100


def render_show(reply: ShowRunReply) -> Rendered:
    """Summarize a run and suggest where to inspect its work."""
    status = reply.status + (f" ({reply.result})" if reply.result else "")
    units = ", ".join(f"{name} {value}" for name, value in sorted(reply.units.items()))
    waiting = ", ".join(f"{name} {value}" for name, value in sorted(reply.waiting.items()) if value)
    lines: tuple[str, ...] = (
        f"workflow {reply.workflow_id}",
        f"position {reply.position} · {reply.ticks} ticks",
        f"units: {units or 'none yet'}",
    )
    if waiting:
        lines += (f"waiting: {waiting}",)
    lines += tuple(
        f"publication {publication.export} -> {publication.target}: {publication.state}"
        for publication in reply.publications
    )
    next_calls: tuple[str, ...] = (
        f"run_units run_id={reply.run_id}",
        f"run_entries run_id={reply.run_id}",
    )
    if reply.status == "active":
        next_calls += ("control_command target=<run and address> kind=tell payload=<message>",)
    return Rendered(f"Run {reply.run_id}: {status}", lines, next_calls)


def render_units(reply: ListUnitsReply) -> Rendered:
    """Show the units on this page and how to continue."""
    lines = tuple(
        f"{unit.address:<34} {unit.kind:<10} {unit.status:<9} attempt {unit.attempt}"
        + (f"  waiting: {unit.wait_reason}" if unit.wait_reason else "")
        + ("  HELD" if unit.held else "")
        for unit in reply.units
    )
    next_calls = (
        (f"run_units run_id={reply.run_id} after={reply.page.next}",) if reply.page.next else ()
    )
    return Rendered(
        f"{len(reply.units)} unit(s) of run {reply.run_id}",
        lines,
        (*next_calls, f"run_entries run_id={reply.run_id} address=<one address above>"),
    )


def render_entries(reply: ListEntriesReply) -> Rendered:
    """List record excerpts and suggest the next page or an entry body."""
    lines = tuple(
        f"#{entry.position:<5} {entry.time:%H:%M:%S} {entry.address:<28} "
        f"{entry.kind:<18} {entry.state}"
        for entry in reply.entries
    )
    if reply.sessions:
        more = f" (+{reply.sessions_more} more)" if reply.sessions_more else ""
        lines += (f"sessions: {', '.join(reply.sessions[:SESSION_NAMES_SHOWN])}{more}",)
    if reply.over_budget:
        lines += (f"(one entry alone is over the budget; {reply.chars} characters)",)
    next_calls: tuple[str, ...] = (
        (f"run_entries run_id={reply.run_id} address={reply.address} after={reply.next}",)
        if (reply.next is not None)
        else ()
    )
    next_calls += (f"run_entry run_id={reply.run_id} address=<one address above>",)
    return Rendered(
        f"{len(reply.entries)} entries at {reply.address or 'the run'}", lines, next_calls
    )


def render_entry(reply: OpenReply) -> Rendered:
    """Show a bounded excerpt and the offset for the next slice."""
    if reply.state != "present":
        return Rendered(f"{reply.address}: the body is {reply.state}", (f"hash {reply.hash}",))
    text = (
        reply.text if reply.text is not None else f"({len(reply.base64 or '')} base64 characters)"
    )
    lines = (
        f"{reply.media_type} · {reply.size:,} bytes · hash {reply.hash}"
        + (" · redacted" if reply.redacted else ""),
        *text.splitlines()[:ENTRY_LINES_SHOWN],
    )
    next_calls = (
        (f"run_entry run_id={reply.run_id} address={reply.address} offset={reply.next}",)
        if (reply.next is not None)
        else ()
    )
    return Rendered(f"{reply.address} from byte {reply.offset}", lines, next_calls)


def render_output(reply: RevisionReply) -> Rendered:
    """Show the recorded facts of an output revision."""
    if reply.revision is None:
        return Rendered("No such output revision (nothing matches, or it is not yours to read)")
    lines = tuple(
        f"{name}: {value}" for name, value in list(reply.revision.items())[:DETAILS_SHOWN]
    )
    return Rendered("Output revision", lines, ("run_output_body <same fields>",))


def render_output_body(reply: OutputBodyReply) -> Rendered:
    """Describe the returned bytes and how to continue reading."""
    if reply.state != "available":
        return Rendered(
            f"Output body {reply.state}" + (f": {reply.availability}" if reply.availability else "")
        )
    lines = (
        f"revision {reply.revision_ref} · hash {reply.hash}",
        f"bytes {reply.offset} to {(reply.offset or 0) + (reply.returned_bytes or 0)} "
        f"of {reply.total_bytes}",
        "the bytes are in `data_base64` of the JSON reply",
    )
    next_calls = (
        (f"run_output_body <same fields> offset={reply.next_offset}",)
        if (reply.next_offset is not None)
        else ()
    )
    return Rendered("Output body", lines, next_calls)


def render_round(reply: PacketReply) -> Rendered:
    """Show the frozen checkpoint packet and the review operations."""
    lines = tuple(
        f"{name}: {str(value)[:PACKET_VALUE_LENGTH]}"
        for name, value in list(reply.packet.items())[:DETAILS_SHOWN]
    )
    return Rendered(
        f"Review round (packet {reply.packet_hash})",
        lines,
        ("control_review_preview / control_review_resolve on the person page",),
    )


def follow_feed(receipt: Mapping[str, JsonValue]) -> tuple[str, ...]:
    """Suggest resuming a feed when the receipt supplies a cursor."""
    cursor = receipt.get("cursor")
    return (f"run_feed <same run> cursor={cursor}",) if cursor else ()


RUN_SHOW = OperationSpec(
    name="run_show",
    title="Show a run",
    today="show_run",
    mode="read",
    request=ShowRunRequest,
    reply=ShowRunReply,
    callers=PEOPLE_AND_AGENTS,
    surfaces=EVERYWHERE,
    summary="Show one run: status, result, position, unit counts, waits and publications.",
    use_when="First look at a run, and to see whether it has ended.",
    field_notes={"run_id": RUN_NOTE},
    effect="reads",
    refuses=("RUN_NOT_FOUND",),
    render=render_show,
    resource=RUN,
    stores=("reads.run_overview", "functions.read_export_deliveries"),
    features=(*FEATURES, "mc.run-control"),
    examples=(
        Example("Show a run", {"run_id": RUN_ID}, after=("launch_start",)),
        Example(
            "A run that does not exist",
            {"run_id": "00000000-0000-4000-8000-000000000000"},
            expect="RUN_NOT_FOUND",
        ),
    ),
)

RUN_UNITS = OperationSpec(
    name="run_units",
    title="List a run's units",
    today="list_units",
    mode="read",
    request=ListUnitsRequest,
    reply=ListUnitsReply,
    callers=PEOPLE_AND_AGENTS,
    surfaces=EVERYWHERE,
    summary="List a run's units in address order with status, wait reason, release result and "
    "seven times.",
    use_when="To find which stage is running, waiting or failed, and its address.",
    field_notes={
        "run_id": RUN_NOTE,
        "status": "Only units in this status.",
        "after": "The previous reply's `next` (an address).",
        "limit": "Units per page: 25, 100 or 500.",
    },
    constraints={
        "after": (ADDRESS,),
    },
    effect="reads",
    bounded_by=("limit",),
    paging=Paging(
        "page", "request `limit` (25, 100 or 500) and `after` (an address); reply `page`", True
    ),
    refuses=("RUN_NOT_FOUND",),
    render=render_units,
    resource=RUN,
    stores=("reads.run_units",),
    features=(*FEATURES, "mc.run-control"),
    examples=(
        Example(
            "The running units",
            {"run_id": RUN_ID, "status": "running", "limit": 25},
            after=("launch_start",),
        ),
    ),
)

RUN_FEED = OperationSpec(
    name="run_feed",
    title="Follow a run's changes",
    today="read_run_feed",
    mode="read",
    request=FeedRequest,
    reply=RecordReply,
    callers=PEOPLE_AND_AGENTS,
    surfaces=frozenset({"api", "cli", "mcp", "socketio"}),
    summary="Read a scoped snapshot of a run, or resume its ordered changes from a cursor.",
    use_when="Watching a run: call again with the cursor the last reply gave.",
    field_notes={
        "run_id": RUN_NOTE,
        "prefix": "Only changes under this address; empty means the whole run.",
        "cursor": "The cursor of the last reply; leave out for a first snapshot.",
        "limit": "Changes per reply.",
    },
    constraints={
        "limit": (Range(1, FEED_LIMIT_MAX),),
        "prefix": (READ_ADDRESS_OR_RUN,),
    },
    effect="reads",
    bounded_by=("limit",),
    paging=Paging(
        "feed",
        "request `cursor` (a UUID the server gave) and `limit` (1-100); the "
        "reply is a receipt holding the next cursor",
    ),
    refuses=("ADDRESS_INVALID", "TARGET_UNAVAILABLE"),
    render=make_receipt_renderer("Run feed", follow_feed),
    resource=RUN,
    stores=("functions.read_run_feed",),
    features=FEATURES,
    examples=(
        Example("A first snapshot", {"run_id": RUN_ID, "limit": 50}, after=("launch_start",)),
        Example(
            "Too many changes at once is refused at the edge",
            {"run_id": RUN_ID, "limit": 5000},
            expect="REQUEST_INVALID",
            offline=True,
        ),
    ),
)

RUN_ENTRIES = OperationSpec(
    name="run_entries",
    title="List a run's record entries",
    today="list_entries",
    mode="read",
    request=ListEntriesRequest,
    reply=ListEntriesReply,
    callers=PEOPLE_AND_AGENTS,
    surfaces=EVERYWHERE,
    summary="List the entries under an address of a run in position order, with excerpts, one "
    "page at a time.",
    use_when="To see what a run's sessions did, step by step.",
    field_notes={
        "run_id": RUN_NOTE,
        "address": "Only entries under this address; empty means the whole run.",
        "after": "The previous reply's `next` (a position).",
        "limit": "Entries per page: 10, 25 or 100.",
        "budget": "At most this many characters in the reply: 2000, 8000 or 32000.",
    },
    constraints={
        "after": (POSITION,),
        "address": (READ_ADDRESS_OR_RUN,),
    },
    effect="reads",
    bounded_by=("limit", "budget"),
    paging=Paging(
        "page",
        "request `limit` (10, 25 or 100), `after` (a NUMBER: a position) and "
        "`budget`; reply `next` (a number), `over_budget`, `chars`",
    ),
    refuses=("ADDRESS_INVALID", "ENTRY_NOT_FOUND"),
    render=render_entries,
    resource=RUN,
    stores=("functions.record_permitted", "reads.unit_entries", "reads.run_sessions"),
    features=FEATURES,
    examples=(
        Example(
            "The first entries of a run", {"run_id": RUN_ID, "limit": 10}, after=("launch_start",)
        ),
    ),
)

RUN_ENTRY = OperationSpec(
    name="run_entry",
    title="Open one record entry",
    today="open",
    mode="read",
    request=OpenRequest,
    reply=OpenReply,
    callers=PEOPLE_AND_AGENTS,
    surfaces=EVERYWHERE,
    summary="Open one entry's body by its address, one slice at a time.",
    use_when="A line of run_entries has a body you need to read in full.",
    field_notes={
        "run_id": RUN_NOTE,
        "address": "The entry's address from run_entries, e.g. `frame/entry:3`.",
        "offset": "The byte to start at; use the last reply's `next`.",
        "limit": "At most this many bytes: 2000, 8000 or 32000.",
    },
    constraints={
        "offset": (POSITION,),
        "address": (READ_ADDRESS,),
    },
    effect="reads",
    bounded_by=("offset", "limit"),
    paging=Paging(
        "slice",
        "request `offset` and `limit` (2000, 8000 or 32000); reply `next` (a "
        "number), `size`, `chars`",
    ),
    refuses=("ADDRESS_INVALID", "SLICE_OUT_OF_RANGE", "ENTRY_NOT_FOUND", "BODY_LOST"),
    render=render_entry,
    resource=RUN,
    stores=("functions.record_permitted", "reads.session_entries"),
    services=("custody",),
    features=FEATURES,
    examples=(
        Example(
            "Open the third entry of `frame`",
            {"run_id": RUN_ID, "address": "frame/entry:3"},
            after=("launch_start",),
        ),
    ),
)

_REVISION_NOTES = {
    "run_id": RUN_NOTE,
    "address": "The stage that made the output.",
    "attempt": "Which attempt of that stage, from 1.",
    "output": "The output's name in the manifest.",
    "revision": "Which revision of the output, from 1.",
}

RUN_OUTPUT = OperationSpec(
    name="run_output",
    title="Read an output revision",
    today="read_output_revision",
    mode="read",
    request=RevisionRequest,
    reply=RevisionReply,
    callers=PEOPLE_AND_AGENTS,
    surfaces=EVERYWHERE,
    summary="Read the custody, checks and decision position of one exact output revision.",
    use_when="To learn whether an output was accepted and where its bytes are.",
    field_notes=_REVISION_NOTES,
    constraints={
        "attempt": (POSITIVE_INT32,),
        "revision": (POSITIVE_INT32,),
        "address": (ADDRESS,),
    },
    effect="reads",
    render=render_output,
    resource=RUN,
    stores=("functions.read_output_revision",),
    features=FEATURES,
    examples=(
        Example(
            "The first revision of `report`",
            {"run_id": RUN_ID, "address": "write", "attempt": 1, "output": "report", "revision": 1},
            after=("launch_start",),
        ),
    ),
)

RUN_OUTPUT_BODY = OperationSpec(
    name="run_output_body",
    title="Read an output's bytes",
    today="read_output_body",
    mode="read",
    request=OutputBodyRequest,
    reply=OutputBodyReply,
    callers=PEOPLE_AND_AGENTS,
    surfaces=EVERYWHERE,
    summary="Open up to 65,536 exact bytes of an authorized output revision.",
    use_when="To read what a run produced.",
    field_notes={
        **_REVISION_NOTES,
        "offset": "The byte to start at; use the last reply's `next_offset`.",
        "limit": "At most this many bytes.",
    },
    constraints={
        "attempt": (POSITIVE_INT32,),
        "revision": (POSITIVE_INT32,),
        "offset": (POSITION,),
        "limit": (Range(1, BODY_SLICE_MAX),),
        "address": (ADDRESS,),
    },
    effect="reads",
    bounded_by=("offset", "limit"),
    paging=Paging(
        "slice",
        "request `offset` and `limit` (1-65536 bytes); reply `next_offset`, "
        "`total_bytes`, `returned_bytes` (a third spelling of the same idea)",
    ),
    render=render_output_body,
    resource=RUN,
    stores=("functions.read_output_revision",),
    services=("custody",),
    features=FEATURES,
    examples=(
        Example(
            "The first 64 KB of `report`",
            {"run_id": RUN_ID, "address": "write", "attempt": 1, "output": "report", "revision": 1},
            after=("launch_start",),
        ),
    ),
)

RUN_HOLD = OperationSpec(
    name="run_hold",
    title="Read a stage's hold",
    today="read_stage_hold",
    mode="read",
    request=StageHoldRequest,
    reply=ChoiceReply,
    callers=PERSON,
    person_only=True,
    needs=("self",),
    surfaces=EVERYWHERE,
    summary="Read the versioned terminal hold assigned to the signed-in reviewer.",
    field_notes={
        "run_id": RUN_NOTE,
        "address": "The held stage.",
        "attempt": "Its attempt, from 1.",
    },
    constraints={
        "attempt": (POSITIVE_INT32,),
        "address": (ADDRESS,),
    },
    effect="reads",
    refuses=("ADDRESS_INVALID", "TARGET_UNAVAILABLE"),
    render=make_receipt_renderer(
        "Stage hold", ("control_answer request_ref=<ref> version=<n> choice=<one>",)
    ),
    resource=RUN,
    stores=("functions.read_stage_hold",),
    features=FEATURES,
)

RUN_ROUND = OperationSpec(
    name="run_round",
    title="Read a review round",
    today="read_task_round",
    mode="read",
    request=PacketRequest,
    reply=PacketReply,
    callers=PERSON,
    person_only=True,
    surfaces=frozenset({"api"}),
    summary="Read the exact revisions frozen in a checkpoint round available to this reviewer.",
    field_notes={
        "run_id": RUN_NOTE,
        "address": "The checkpoint stage.",
        "round": "The round, from 1.",
    },
    constraints={
        "round": (POSITIVE_INT32,),
        "address": (ADDRESS,),
    },
    effect="reads",
    refuses=("RUN_NOT_FOUND",),
    render=render_round,
    resource=RUN,
    stores=("reads.read_task_round",),
    features=("mc.human-review",),
)

RUN_SPEND = OperationSpec(
    name="run_spend",
    title="Read a run's budget and spend",
    today="read_money_account",
    mode="read",
    request=MoneyLookup,
    reply=CommandReply,
    callers=PERSON,
    person_only=True,
    surfaces=frozenset({"api", "page"}),
    summary="Read the run allocation, displayed budget tasks, sealed price and priced usage.",
    field_notes={
        "run_id": RUN_NOTE,
        "after": "Only postings after this position.",
        "through": "Only postings up to this position.",
    },
    constraints={
        "after": (POSITION,),
        "through": (POSITION,),
    },
    effect="reads",
    bounded_by=("after", "through"),
    paging=Paging("feed", "request `after` and `through` (positions); the reply is a receipt"),
    refuses=("TARGET_UNAVAILABLE", "ACT_INVALID"),
    render=make_receipt_renderer("Run spend"),
    resource=RUN,
    stores=("functions.read_money_account",),
    features=("mc.run-control",),
)

RUN_SUBSCRIPTION = OperationSpec(
    name="run_subscription",
    title="Read a versioned run subscription",
    status="new",
    mode="read",
    request=SubscriptionRequest,
    reply=RecordReply,
    callers=PERSON,
    person_only=True,
    surfaces=frozenset({"api", "socketio"}),
    summary="Read a current snapshot, a history page or changes in the same authorized scope.",
    field_notes={
        "run_id": RUN_NOTE,
        "protocol": "The selected subscription protocol, mc.subscription/1.",
        "projection": "The version of the run projection.",
        "path": "Decoded structural segments. Keep a slash in an item key in one segment.",
        "depth": "Maximum address depth below the path.",
        "kinds": "Distinct durable kinds within the selected detail. Include closes with opens.",
        "detail": "Status excludes the record. Activity includes permitted entry transitions.",
        "heads": "Distinct views to rebuild from scoped history.",
        "start": "Current open items, retained history or resume from a cursor.",
        "cursor": "The committed opaque mark, required only for resume.",
        "through": "Optional inclusive upper mark for fixed-cut replay.",
        "limit": "Maximum rows per reply.",
        "max_bytes": "Negotiated Socket.IO frame credit in bytes.",
    },
    constraints={
        "limit": (Range(1, FEED_LIMIT_MAX),),
        "depth": (Range(0, MAX_READ_ADDRESS),),
        "max_bytes": (Range(16384, 1048576),),
        "path": (Length(0, 600, unit="items"),),
        "kinds": (Length(0, 100, unit="items"),),
        "heads": (Length(0, 8, unit="items"),),
        "projection": (Length(1, 64),),
        "protocol": (Length(1, 64),),
    },
    effect="reads",
    bounded_by=("limit",),
    paging=Paging("feed", "request `cursor` and `limit` with start resume to follow the receipt"),
    refuses=("ADDRESS_INVALID", "TARGET_UNAVAILABLE"),
    render=make_receipt_renderer("Run subscription"),
    resource=RUN,
    stores=("functions.read_run_subscription",),
    features=FEATURES,
    examples=(
        Example(
            "Current run snapshot",
            {"run_id": RUN_ID, "protocol": "mc.subscription/1"},
            after=("launch_start",),
        ),
    ),
)

SPECS = (
    RUN_SHOW,
    RUN_UNITS,
    RUN_FEED,
    RUN_SUBSCRIPTION,
    RUN_ENTRIES,
    RUN_ENTRY,
    RUN_OUTPUT,
    RUN_OUTPUT_BODY,
    RUN_HOLD,
    RUN_ROUND,
    RUN_SPEND,
)
