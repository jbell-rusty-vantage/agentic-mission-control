"""Declare control commands, run acts and review operations for the registry.

Most operations return a receipt that carries the outcome. Stopping an invisible
run returns the RUN_NOT_FOUND refusal.
"""

from collections.abc import Mapping
from uuid import UUID

from mission_control.application.engine.output_edits import EditReply, EditRequest
from mission_control.application.engine.review_inputs import ControlPreview, EditCandidate
from mission_control.application.engine.run_reads import (
    ExtendLimitRequest,
    LimitReply,
    ShowRunRequest,
    StopRunReply,
)
from mission_control.application.engine.steering import (
    Command,
    CommandLookup,
    CommandReply,
    ContextFile,
    MoneyPolicy,
)
from mission_control.application.engine.task_rounds import ReviewDecision, ReviewReply
from mission_control.application.record.entry_reads import ChoiceReply, ChoiceRequest
from mission_control.domain.json_value import JsonValue
from mission_control.domain.surface.edge_types import PrincipalKind, Surface
from mission_control.domain.surface.operation_spec import (
    Completion,
    Example,
    OperationSpec,
    Rendered,
    Repeat,
    TodayFacts,
)
from mission_control.domain.surface.receipt_render import make_receipt_renderer

FEATURES = ("mc.run-control",)
REVIEW = ("mc.human-review",)
PEOPLE_AND_AGENTS: frozenset[PrincipalKind] = frozenset({"person", "agent"})
PERSON: frozenset[PrincipalKind] = frozenset({"person"})
PAGE: frozenset[Surface] = frozenset({"page"})
API: frozenset[Surface] = frozenset({"api"})
RUN_ID = "0b6f2c1e-58a4-4f2b-9d53-0f6f3c1f7a10"
TARGET_NOTE = (
    "Which unit of which run: `{run_id, address, attempt, generation}`, as run_units "
    "shows them. For pause, resume and stop of the whole run: attempt 0, generation 1."
)
ONCE = Repeat(
    "request_id",
    "The first receipt again: the database accepts an act once for a request id.",
    verified=False,
)
# Read in accept_command.sql: one row per (sender, request id); other content under the same
# request id answers the state MCF01.
COMMAND_ONCE = Repeat(
    "request_id",
    "The first receipt again. The same request id with a "
    "different command answers the state `MCF01` and changes nothing.",
)
LATER = Completion(
    "later",
    ("run_show", "run_feed"),
    "The receipt means it was accepted. The engine applies it at the run's next boundary.",
)


def render_stop(reply: StopRunReply) -> Rendered:
    """Summarize the recorded stop and where to watch it take effect."""
    return Rendered(
        f"Stop requested for run {reply.run_id}",
        (f"at position {reply.position}", f"woke: {', '.join(reply.scopes) or 'nothing'}"),
        (f"run_show run_id={reply.run_id}",),
    )


def render_limit(reply: LimitReply) -> Rendered:
    """Show the new limit or the state that prevented it."""
    if reply.state != "accepted":
        return Rendered("The run moved on or the unit has no held limit (nothing was changed)")
    lines = tuple(f"{name}: {value}" for name, value in (reply.receipt or {}).items())
    return Rendered("Limit extended", lines, ("run_units run_id=<the run>",))


def follow_command(_receipt: Mapping[str, JsonValue]) -> tuple[str, ...]:
    """Suggest reading the receipt of the submitted command."""
    return ("control_command_show run_id=<run> sender=<you> id=<request id>",)


# ---------------------------------------------------------------- commands

CONTROL_COMMAND = OperationSpec(
    name="control_command",
    title="Send a command to a run or a unit",
    today="accept_command",
    today_facts=TodayFacts(
        owner="Command desk",
        group="steer",
        summary="Apply a scoped run control or queue a command for the addressed generation.",
    ),
    mode="act",
    request=Command,
    reply=CommandReply,
    callers=PEOPLE_AND_AGENTS,
    surfaces=frozenset({"api", "cli", "mcp", "page"}),
    signed_on_page=True,
    summary="Tell, interrupt, relay to, add context to, pause, resume or stop a running unit, or "
    "raise the run's budget; returns a receipt.",
    use_when="Steering a run while it works; run_units first to find the unit's address.",
    field_notes={
        "target": TARGET_NOTE,
        "kind": "tell, add_context, interrupt, relay, pause, resume, stop or raise_budget.",
        "payload": "By kind: tell/interrupt `{message}`; add_context `{attachments}`; resume "
        "`{pause_ref}`; pause, stop, relay `{}`; raise_budget a signed ceiling.",
    },
    effect="starts_work",
    render=make_receipt_renderer("Command", follow_command),
    resource=("run", "target.run_id"),
    stores=("functions.accept_command", "functions.apply_control_command"),
    services=("temporal",),
    repeat=COMMAND_ONCE,
    completion=Completion(
        "later",
        ("control_command_show", "run_feed"),
        "The unit applies an accepted command at its next turn.",
    ),
    features=FEATURES,
    examples=(
        Example(
            "Tell a unit to focus",
            {
                "target": {"run_id": RUN_ID, "address": "frame", "attempt": 1, "generation": 1},
                "kind": "tell",
                "payload": {"message": "Focus on primary sources."},
            },
            reply=CommandReply({"state": "accepted", "command": "c-41", "position": 112}),
            after=("launch_start",),
        ),
    ),
)

CONTROL_COMMAND_SHOW = OperationSpec(
    name="control_command_show",
    title="Read a command's receipt",
    today="read_command",
    today_facts=TodayFacts(
        owner="Command desk",
        group="steer",
        summary="Read the receipt for one addressed command.",
    ),
    mode="read",
    request=CommandLookup,
    reply=CommandReply,
    callers=PEOPLE_AND_AGENTS,
    surfaces=frozenset({"api", "cli", "mcp", "page"}),
    summary="Read the receipt for one addressed command.",
    use_when="To learn whether a command you sent was delivered and applied.",
    field_notes={
        "run_id": "The run the command was sent to.",
        "sender": "The principal that sent it.",
        "id": "The command's id: the request id it was sent with.",
    },
    effect="reads",
    render=make_receipt_renderer("Command receipt"),
    resource=("run", "run_id"),
    stores=("functions.read_command",),
    features=FEATURES,
    examples=(
        Example(
            "Was my command applied?",
            {
                "run_id": RUN_ID,
                "sender": "5f0e7a42-1c3b-4e8f-a6d2-9b1f0c2e3d44",
                "id": "0191f3a8-6f1e-7c3a-9b2d-3e4f5a6b7c8d",
            },
            after=("control_command",),
        ),
    ),
)

CONTROL_ADD_CONTEXT = OperationSpec(
    name="control_add_context",
    title="Attach a file for a unit",
    today="register_context_file",
    today_facts=TodayFacts(
        owner="Command desk",
        group="steer",
        summary="Attach immutable file bytes to one addressed generation.",
    ),
    mode="act",
    request=ContextFile,
    reply=CommandReply,
    callers=PEOPLE_AND_AGENTS,
    surfaces=frozenset({"api", "cli", "mcp", "page"}),
    summary="Attach immutable file bytes to one addressed generation, for an add_context command.",
    use_when="Before control_command kind=add_context: this stores the file it will name.",
    field_notes={
        "target": TARGET_NOTE,
        "ref": "A short name for the file, used again in the add_context command.",
        "data_base64": "The file's bytes in base64; at most 65,536 bytes.",
    },
    effect="writes",
    render=make_receipt_renderer(
        "Context file", ("control_command target=<same> kind=add_context payload=<attachments>",)
    ),
    resource=("run", "target.run_id"),
    stores=("functions.register_steering_file", "functions.record_blob"),
    services=("custody",),
    repeat=Repeat(
        "content", "The same receipt: the file is named by the hash of its bytes.", verified=False
    ),
    features=FEATURES,
    examples=(
        Example(
            "Attach a short note",
            {
                "target": {"run_id": RUN_ID, "address": "frame", "attempt": 1, "generation": 1},
                "ref": "scope-note",
                "data_base64": "Rm9jdXMgb24gMjAyNi4=",
            },
            after=("launch_start",),
        ),
    ),
)

# ---------------------------------------------------------------- the run

CONTROL_STOP = OperationSpec(
    name="control_stop",
    title="Stop a run",
    today="stop_run",
    today_facts=TodayFacts(
        owner="Run ledger",
        group=None,
        summary="Request a durable stop of an active run and its outstanding work.",
        surfaces=API,
    ),
    mode="act",
    request=ShowRunRequest,
    reply=StopRunReply,
    callers=PERSON,
    person_only=True,
    surfaces=frozenset({"api", "cli"}),
    summary="Request a durable stop of an active run and its outstanding work.",
    field_notes={"run_id": "The run to stop."},
    effect="destructive",
    refuses=("RUN_NOT_FOUND",),
    render=render_stop,
    resource=("run", "run_id"),
    stores=("functions.request_run_stop",),
    services=("temporal",),
    repeat=Repeat(
        "state",
        "The first stop's receipt again: the contract function records the "
        "first stop of a run and returns it to every later one.",
    ),
    completion=Completion(
        "later",
        ("run_show",),
        "The stop is recorded and the engine is woken. Units stop at their next "
        "boundary; run_show then says `ended`.",
    ),
    features=FEATURES,
    examples=(
        Example(
            "Stop a run",
            {"run_id": RUN_ID},
            reply=StopRunReply(run_id=UUID(RUN_ID), position=214, scopes=("",)),
            after=("launch_start",),
        ),
    ),
)

CONTROL_EXTEND_LIMIT = OperationSpec(
    name="control_extend_limit",
    title="Raise a map or loop limit",
    today="extend_container_limit",
    today_facts=TodayFacts(
        owner="Run ledger",
        group=None,
        summary="Increase a held map or loop limit at the displayed run position.",
    ),
    mode="act",
    request=ExtendLimitRequest,
    reply=LimitReply,
    callers=PERSON,
    person_only=True,
    surfaces=API,
    summary="Increase a held map or loop limit at the displayed run position.",
    field_notes={
        "run_id": "The run.",
        "address": "The map or loop stage held at its limit.",
        "position": "The run position you were shown; a stale one is refused.",
        "limit": "The new limit.",
    },
    effect="starts_work",
    render=render_limit,
    resource=("run", "run_id"),
    stores=("functions.extend_container_limit",),
    services=("temporal",),
    repeat=ONCE,
    completion=LATER,
    features=FEATURES,
)

CONTROL_BUDGET = OperationSpec(
    name="control_budget",
    title="Set the budget policy",
    today="configure_run_budget_policy",
    today_facts=TodayFacts(
        owner="Budget and limiter",
        group=None,
        summary="Set the signed-in sponsor's USD ceiling and price policy.",
    ),
    mode="act",
    request=MoneyPolicy,
    reply=CommandReply,
    callers=PERSON,
    person_only=True,
    signed_on_page=True,
    surfaces=frozenset({"api", "page"}),
    summary="Set the signed-in sponsor's USD ceiling and price policy.",
    field_notes={
        "expected_version": "The policy version you were shown; a newer one refuses the change.",
        "maximum_usd": "The ceiling in US dollars, as a decimal text.",
        "price_ref": "The price list to charge by.",
        "usd_per_token": "The price per token, as a decimal text.",
    },
    effect="writes",
    render=make_receipt_renderer("Budget policy"),
    stores=("functions.configure_money_policy",),
    repeat=Repeat(
        "state", "A second change at the same `expected_version` no longer matches.", verified=False
    ),
    features=FEATURES,
)

# ---------------------------------------------------------------- people

CONTROL_ANSWER = OperationSpec(
    name="control_answer",
    title="Answer a stage's question",
    today="apply_request_answer",
    today_facts=TodayFacts(
        owner="Session recorder",
        group="launch_and_watch",
        summary="Answer a versioned stage decision addressed to the signed-in person.",
    ),
    mode="act",
    request=ChoiceRequest,
    reply=ChoiceReply,
    callers=PERSON,
    person_only=True,
    signed_on_page=True,
    surfaces=frozenset({"api", "cli", "mcp", "page"}),
    summary="Answer a versioned stage decision addressed to the signed-in person.",
    field_notes={
        "request_ref": "The request, as run_hold shows it.",
        "version": "The version of the request you are answering.",
        "choice": "One of the choices the request offers.",
    },
    effect="starts_work",
    render=make_receipt_renderer("Answer"),
    resource=("stage_request", "request_ref"),
    stores=("functions.apply_request_answer",),
    services=("temporal",),
    repeat=Repeat("state", "An answered version is no longer open.", verified=False),
    completion=LATER,
    features=("mc.observe-explain",),
)

CONTROL_REVIEW_RESOLVE = OperationSpec(
    name="control_review_resolve",
    title="Resolve a review round",
    today="resolve_review",
    today_facts=TodayFacts(
        owner="Checkpoint rounds",
        group=None,
        summary="Resolve the displayed checkpoint round using an action signed on the person page.",
    ),
    mode="act",
    request=ReviewDecision,
    reply=ReviewReply,
    callers=PERSON,
    person_only=True,
    signed_on_page=True,
    surfaces=PAGE,
    summary="Resolve the displayed checkpoint round using an action signed on the person page.",
    field_notes={
        "kind": "Always `checkpoint`.",
        "task": "`<run id>/<checkpoint address>`.",
        "round": "The round you were shown.",
        "packet_hash": "The hash of the packet you were shown (run_round).",
        "decision_id": "Your id for this decision; a repeat uses the same one.",
        "purpose": "Always `checkpoint`.",
        "result_hash": "The hash of `{action, payload}`.",
        "action": "accept, revise, redo, edit_it_yourself, stop or go_back.",
        "payload": "What the action needs, by action.",
    },
    effect="starts_work",
    render=make_receipt_renderer("Review"),
    resource=("review_round", "task"),
    stores=("functions.resolve_checkpoint",),
    services=("temporal",),
    repeat=Repeat("request_id", "The same receipt for the same `decision_id`.", verified=False),
    completion=LATER,
    features=REVIEW,
)

CONTROL_REVIEW_EDIT = OperationSpec(
    name="control_review_edit",
    title="Prepare your own edit of a reviewed output",
    today="prepare_review_edit",
    today_facts=TodayFacts(
        owner="Checkpoint rounds",
        group=None,
        summary="Validate replacement bytes for this displayed review revision.",
    ),
    mode="act",
    request=EditCandidate,
    reply=EditReply,
    callers=PERSON,
    person_only=True,
    surfaces=API,
    summary="Validate replacement bytes for this displayed review revision.",
    use_when="Before control_review_resolve with the action edit_it_yourself.",
    field_notes={
        "run_id": "The run.",
        "address": "The checkpoint stage.",
        "round": "The round you were shown.",
        "parent": "The revision you are replacing.",
        "data_base64": "Your replacement bytes, in base64.",
    },
    effect="writes",
    render=make_receipt_renderer(
        "Review edit", ("control_review_resolve action=edit_it_yourself ... (on the page)",)
    ),
    resource=("run", "run_id"),
    stores=("functions.review_edit_input", "functions.record_blob"),
    services=("custody",),
    repeat=Repeat("content", "The same receipt for the same bytes.", verified=False),
    features=REVIEW,
)

CONTROL_REVIEW_PREVIEW = OperationSpec(
    name="control_review_preview",
    title="Preview a stop or go-back",
    today="preview_review_control",
    today_facts=TodayFacts(
        owner="Checkpoint rounds",
        group=None,
        summary="Inspect the concrete stages and versions affected by a checkpoint control.",
    ),
    mode="read",
    request=ControlPreview,
    reply=EditReply,
    callers=PERSON,
    person_only=True,
    surfaces=API,
    summary="Inspect the concrete stages and versions affected by a checkpoint control.",
    use_when="Before resolving a review with stop or go_back: it shows what would be undone.",
    field_notes={
        "run_id": "The run.",
        "address": "The checkpoint stage.",
        "round": "The round you were shown.",
        "action": "stop or go_back.",
        "stage": "For go_back: the stage to return to.",
    },
    effect="reads",
    render=make_receipt_renderer("Control preview"),
    resource=("run", "run_id"),
    stores=("functions.review_control_preview",),
    features=REVIEW,
)

CONTROL_EDIT_OUTPUT = OperationSpec(
    name="control_edit_output",
    title="Confirm a reviewed edit",
    today="edit_output",
    today_facts=TodayFacts(
        owner="Output ledger",
        group=None,
        summary="Confirm the reviewed replacement of one exact file or text output.",
    ),
    mode="act",
    request=EditRequest,
    reply=EditReply,
    callers=PERSON,
    person_only=True,
    surfaces=API,
    summary="Confirm the reviewed replacement of one exact file or text output.",
    field_notes={
        "request_ref": "The approved edit request.",
        "displayed_revision": "The revision you were shown and are replacing.",
        "data_base64": "The replacement bytes, in base64.",
    },
    effect="writes",
    render=make_receipt_renderer("Output edit"),
    resource=("output_edit", "request_ref"),
    stores=(
        "functions.inspect_output_edit",
        "functions.confirm_output_edit",
        "functions.record_blob",
    ),
    services=("custody", "temporal"),
    repeat=Repeat("content", "The same receipt for the same bytes.", verified=False),
    completion=LATER,
    features=REVIEW,
)

SPECS = (
    CONTROL_COMMAND,
    CONTROL_COMMAND_SHOW,
    CONTROL_ADD_CONTEXT,
    CONTROL_STOP,
    CONTROL_EXTEND_LIMIT,
    CONTROL_BUDGET,
    CONTROL_ANSWER,
    CONTROL_REVIEW_RESOLVE,
    CONTROL_REVIEW_EDIT,
    CONTROL_REVIEW_PREVIEW,
    CONTROL_EDIT_OUTPUT,
)
