"""Declare commands, run acts, reviews, forks and takeover for the registry.

A reply is a receipt that carries the outcome (accepted, applied, selected, a
transfer's phase). A failure is a refusal with its code (`control_codes`, U23).
"""

from collections.abc import Mapping
from uuid import UUID

from mission_control.application.engine.fork_groups import CompareLines, ForkStart, LineChoice
from mission_control.application.engine.fork_plans import ForkReply, ForkRequest
from mission_control.application.engine.output_edits import EditReply, EditRequest
from mission_control.application.engine.review_inputs import ControlPreview, EditCandidate
from mission_control.application.engine.run_reads import (
    ExtendLimitRequest,
    LimitReply,
    ProbeEffectReply,
    ProbeEffectRequest,
    RetryAgentReply,
    RetryAgentRequest,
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
from mission_control.application.people.page_acts import PersonReply
from mission_control.application.people.takeover import Takeover, TakeoverReturn, Workspace
from mission_control.application.record.entry_reads import ChoiceReply, ChoiceRequest
from mission_control.domain.json_value import JsonValue
from mission_control.domain.surface.constraints import (
    ADDRESS_CHARS,
    POSITION,
    POSITIVE_INT32,
    SHA256_HASH,
    SHORT_NAME,
    Constraint,
    Length,
    OneOf,
    Range,
)
from mission_control.domain.surface.edge_types import PrincipalKind, Surface
from mission_control.domain.surface.operation_spec import (
    Completion,
    Example,
    OperationSpec,
    Rendered,
    Repeat,
)
from mission_control.domain.surface.receipt_render import make_receipt_renderer

FEATURES = ("mc.run-control",)
REVIEW = ("mc.human-review",)

# The limits the control specs declare (U14). The edge refuses a value outside them.
# A unit's address in the record, 1 to 900 characters.
ADDRESS = Length(1, ADDRESS_CHARS)
# A command's target: an empty address is the whole run; attempt 0 is the unit, not one attempt.
TARGET_LIMITS: Mapping[str, tuple[Constraint, ...]] = {
    "target.address": (Length(0, ADDRESS_CHARS),),
    "target.attempt": (Range(0, POSITIVE_INT32.high),),
    "target.generation": (POSITIVE_INT32,),
}
# An id a caller chooses for its command or decision: as long as a request id may be.
CALLER_ID_CHARS = 128
# A context file holds at most 64 KiB, so its base64 text is at most 87,384 characters.
CONTEXT_FILE_BASE64_CHARS = 87_384
# An answer's choice is stored in at most 1,024 bytes, so it has at most 1,024 characters.
ANSWER_CHOICE_CHARS = 1024
# A fork splits a run into at most 16 lines.
FORK_LINES_MOST = 16
# A pause's ref as the notebook names it.
PAUSE_REF_CHARS = 256
# The one review kind and purpose built: a checkpoint.
CHECKPOINT = OneOf(("checkpoint",))
REVIEW_ACTIONS = OneOf(("accept", "revise", "redo", "edit_it_yourself", "stop", "go_back"))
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
# request id is refused CONTENT_CONFLICT.
COMMAND_ONCE = Repeat(
    "request_id",
    "The first receipt again. The same request id with a "
    "different command is refused CONTENT_CONFLICT and changes nothing.",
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


def render_retry_agent(reply: RetryAgentReply) -> Rendered:
    """Distinguish a queued retry from a completed stage."""
    return Rendered(
        f"Retry requested for {reply.address}",
        (
            f"Attempt {reply.next_attempt} can incur new provider charges.",
            f"Attempt {reply.attempt} remains in the mission record.",
        ),
        (f"run_units run_id={reply.run_id}",),
    )


def render_probe(reply: ProbeEffectReply) -> Rendered:
    """Describe the scheduled observation without asserting supplier confirmation."""
    return Rendered(
        f"Status lookup requested for {reply.address}",
        (
            f"Attempt {reply.probe_attempt} checks the key from attempt {reply.original_attempt}.",
            "The original request will not be sent again.",
        ),
        (f"run_units run_id={reply.run_id}",),
    )


def render_limit(reply: LimitReply) -> Rendered:
    """Show the new limit (a stale position or no held limit is refused TARGET_CHANGED)."""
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
    mode="act",
    request=Command,
    reply=CommandReply,
    callers=PEOPLE_AND_AGENTS,
    needs_by_kind={"raise_budget": ("fresh_passkey",)},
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
    constraints=TARGET_LIMITS,
    effect="starts_work",
    refuses=("TARGET_UNAVAILABLE", "TARGET_CHANGED", "CONTENT_CONFLICT", "ACT_INVALID"),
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
            reply=lambda: CommandReply(
                receipt={"state": "accepted", "command": "c-41", "position": 112}
            ),
            after=("launch_start",),
        ),
        Example(
            "An attempt that cannot exist is refused at the edge",
            {
                "target": {"run_id": RUN_ID, "address": "frame", "attempt": -1, "generation": 1},
                "kind": "tell",
                "payload": {"message": "x"},
            },
            expect="REQUEST_INVALID",
            offline=True,
        ),
    ),
)

CONTROL_COMMAND_SHOW = OperationSpec(
    name="control_command_show",
    title="Read a command's receipt",
    today="read_command",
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
    constraints={
        "id": (Length(1, CALLER_ID_CHARS),),
    },
    effect="reads",
    refuses=("TARGET_UNAVAILABLE",),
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
    constraints={
        **TARGET_LIMITS,
        "ref": (SHORT_NAME,),
        "data_base64": (Length(0, CONTEXT_FILE_BASE64_CHARS),),
    },
    effect="writes",
    refuses=("TARGET_UNAVAILABLE", "TARGET_CHANGED", "CONTENT_CONFLICT", "ACT_INVALID"),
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
    mode="act",
    request=ShowRunRequest,
    reply=StopRunReply,
    callers=PERSON,
    person_only=True,
    surfaces=frozenset({"api", "cli"}),
    summary="Request a durable stop of an active run and its outstanding work.",
    field_notes={"run_id": "The run to stop."},
    effect="destructive",
    refuses=("TARGET_UNAVAILABLE",),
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
            reply=lambda: StopRunReply(run_id=UUID(RUN_ID), position=214, scopes=("",)),
            after=("launch_start",),
        ),
    ),
)

CONTROL_PROBE_EFFECT = OperationSpec(
    name="control_probe_effect",
    status="new",
    title="Check an uncertain effect",
    mode="act",
    request=ProbeEffectRequest,
    reply=ProbeEffectReply,
    callers=PERSON,
    person_only=True,
    surfaces=API,
    summary=(
        "As sponsor, request a status lookup for a top-level effect waiting for confirmation "
        "on the selected line. The original key and inputs stay fixed. An inconclusive lookup "
        "leaves the effect waiting."
    ),
    field_notes={
        "run_id": "The active run you sponsored.",
        "address": "The top-level effect whose target supports status lookup.",
        "attempt": "The attempt waiting with detail uncertain.",
        "position": "The run position displayed when you inspected the wait.",
    },
    constraints={"attempt": (POSITIVE_INT32,), "position": (POSITION,), "address": (ADDRESS,)},
    effect="starts_work",
    refuses=("TARGET_CHANGED",),
    render=render_probe,
    resource=("run", "run_id"),
    stores=("functions.request_effect_probe",),
    services=("temporal",),
    repeat=ONCE,
    completion=LATER,
    features=FEATURES,
)

CONTROL_RETRY_AGENT = OperationSpec(
    name="control_retry_agent",
    status="new",
    title="Retry a faulted agent",
    mode="act",
    request=RetryAgentRequest,
    reply=RetryAgentReply,
    callers=PERSON,
    person_only=True,
    surfaces=API,
    summary=(
        "As sponsor, request a fresh attempt for a faulted top-level agent on the selected "
        "line. This can incur new model charges. The failed attempt must have a complete "
        "isolated record, only immutable launch inputs, no external calls besides its "
        "model and no edits or output revisions. Earlier costs and records remain."
    ),
    field_notes={
        "run_id": "The active run you sponsored.",
        "address": "The top-level agent whose wait detail is fault.",
        "attempt": "The settled attempt you inspected.",
        "position": "The run position displayed when you inspected the fault.",
    },
    constraints={"attempt": (POSITIVE_INT32,), "position": (POSITION,), "address": (ADDRESS,)},
    effect="starts_work",
    refuses=("TARGET_CHANGED",),
    render=render_retry_agent,
    resource=("run", "run_id"),
    stores=("functions.request_agent_retry",),
    services=("temporal",),
    repeat=ONCE,
    completion=LATER,
    features=FEATURES,
)

CONTROL_EXTEND_LIMIT = OperationSpec(
    name="control_extend_limit",
    title="Raise a map or loop limit",
    today="extend_container_limit",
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
    constraints={
        "limit": (POSITIVE_INT32,),
        "position": (POSITION,),
        "address": (ADDRESS,),
    },
    effect="starts_work",
    refuses=("TARGET_CHANGED",),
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
    mode="act",
    request=MoneyPolicy,
    reply=CommandReply,
    callers=PERSON,
    person_only=True,
    needs=("fresh_passkey", "self_outside_production"),
    signed_on_page=True,
    surfaces=frozenset({"api", "page"}),
    summary="Set the signed-in sponsor's USD ceiling and price policy.",
    field_notes={
        "expected_version": "The policy version you were shown; a newer one refuses the change.",
        "maximum_usd": "The ceiling in US dollars, as a decimal text.",
        "price_ref": "The price list to charge by.",
        "usd_per_token": "The price per token, as a decimal text.",
    },
    constraints={
        "expected_version": (POSITION,),
    },
    effect="writes",
    refuses=("TARGET_UNAVAILABLE", "TARGET_CHANGED", "ACT_INVALID", "FUNDING_REQUIRED"),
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
    mode="act",
    request=ChoiceRequest,
    reply=ChoiceReply,
    callers=PERSON,
    person_only=True,
    needs=("self",),
    signed_on_page=True,
    surfaces=frozenset({"api", "cli", "mcp", "page"}),
    summary="Answer a versioned stage decision addressed to the signed-in person.",
    field_notes={
        "request_ref": "The request, as run_hold shows it.",
        "version": "The version of the request you are answering.",
        "choice": "One of the choices the request offers.",
    },
    constraints={
        "version": (POSITIVE_INT32,),
        "choice": (Length(1, ANSWER_CHOICE_CHARS),),
    },
    effect="starts_work",
    refuses=("TARGET_UNAVAILABLE", "TARGET_CHANGED", "ACT_INVALID"),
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
    mode="act",
    request=ReviewDecision,
    reply=ReviewReply,
    callers=PERSON,
    person_only=True,
    needs=("fresh_passkey",),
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
    constraints={
        "kind": (CHECKPOINT,),
        "purpose": (CHECKPOINT,),
        "round": (POSITIVE_INT32,),
        "decision_id": (Length(1, CALLER_ID_CHARS),),
        "result_hash": (SHA256_HASH,),
        "action": (REVIEW_ACTIONS,),
    },
    effect="starts_work",
    refuses=("TARGET_UNAVAILABLE", "TARGET_CHANGED", "CONTENT_CONFLICT", "ACT_INVALID"),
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
    constraints={
        "round": (POSITIVE_INT32,),
        "address": (ADDRESS,),
    },
    effect="writes",
    refuses=("TARGET_UNAVAILABLE", "ACT_INVALID", "REJUDGE_REQUIRED"),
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
    constraints={
        "round": (POSITIVE_INT32,),
        "address": (ADDRESS,),
    },
    effect="reads",
    refuses=("TARGET_UNAVAILABLE",),
    render=make_receipt_renderer("Control preview"),
    resource=("run", "run_id"),
    stores=("functions.review_control_preview",),
    features=REVIEW,
)

CONTROL_EDIT_OUTPUT = OperationSpec(
    name="control_edit_output",
    title="Confirm a reviewed edit",
    today="edit_output",
    mode="act",
    request=EditRequest,
    reply=EditReply,
    callers=PERSON,
    person_only=True,
    needs=("self",),
    surfaces=API,
    summary="Confirm the reviewed replacement of one exact file or text output.",
    field_notes={
        "request_ref": "The approved edit request.",
        "displayed_revision": "The revision you were shown and are replacing.",
        "data_base64": "The replacement bytes, in base64.",
    },
    effect="writes",
    refuses=(
        "TARGET_UNAVAILABLE",
        "TARGET_CHANGED",
        "CONTENT_CONFLICT",
        "ACT_INVALID",
        "REJUDGE_REQUIRED",
    ),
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

# ---------------------------------------------------------------- forks

CONTROL_FORK_PREPARE = OperationSpec(
    name="control_fork_prepare",
    title="Prepare a fork",
    today="prepare_fork",
    mode="act",
    request=ForkRequest,
    reply=ForkReply,
    callers=PEOPLE_AND_AGENTS,
    surfaces=frozenset({"api", "cli", "mcp"}),
    summary="Freeze a continuation plan at an exact visible checkpoint and prepare its variants.",
    use_when="To try other instructions from a point of a run without changing the run itself.",
    field_notes={
        "source": "The point to fork from: "
        "`{run_id, address, attempt, generation, entry, position}`.",
        "variants": "1 to 16 variants, each `{name, allocation: {USD}, instruction?, message?}`.",
    },
    constraints={
        "variants": (Length(1, FORK_LINES_MOST, "items"),),
        "source.address": (ADDRESS,),
        "source.generation": (POSITIVE_INT32,),
        "source.position": (Range(1, POSITION.high),),
    },
    effect="writes",
    refuses=("FORK_POINT_UNAVAILABLE", "TARGET_UNAVAILABLE", "CONTENT_CONFLICT", "ACT_INVALID"),
    render=make_receipt_renderer(
        "Fork plan", ("a person starts it on the page (control_fork_start)",)
    ),
    resource=("run", "source.run_id"),
    stores=("functions.read_fork_source", "functions.store_fork_preview", "functions.record_blob"),
    services=("custody",),
    repeat=Repeat(
        "content", "The same plan: it is named by the hash of the request.", verified=False
    ),
    completion=Completion(
        "later",
        ("control_fork_compare",),
        "Nothing runs yet. A person approves and starts the variants on the page.",
    ),
    features=FEATURES,
    examples=(
        Example(
            "Fork one stage with a sharper instruction",
            {
                "source": {
                    "run_id": RUN_ID,
                    "address": "frame",
                    "attempt": 1,
                    "generation": 1,
                    "entry": "frame/entry:7",
                    "position": 96,
                },
                "variants": [
                    {
                        "name": "primary-only",
                        "allocation": {"USD": "0.50"},
                        "instruction": "Use primary sources only.",
                    }
                ],
            },
            after=("launch_start",),
        ),
    ),
)

CONTROL_FORK_COMPARE = OperationSpec(
    name="control_fork_compare",
    title="Compare two lines of a fork",
    today="compare_lines",
    mode="read",
    request=CompareLines,
    reply=ForkReply,
    callers=PEOPLE_AND_AGENTS,
    surfaces=frozenset({"api", "cli", "mcp"}),
    summary="Freeze or reopen two authorized lines at their accounting and output cutoffs.",
    use_when="Two variants of a fork have run and you need their outputs and costs side by side.",
    field_notes={
        "left": "One line's run.",
        "right": "The other line's run.",
        "snapshot_ref": "A comparison frozen earlier, to reopen it.",
        "judge_run": "A run that judged the two, if one did.",
        "left_revision": "The left line's output revision to compare.",
        "right_revision": "The right line's output revision to compare.",
    },
    effect="reads",
    refuses=("TARGET_UNAVAILABLE",),
    render=make_receipt_renderer("Comparison"),
    resource=("run", "left"),
    stores=("functions.compare_fork_judge",),
    features=FEATURES,
    examples=(
        Example(
            "Compare two variants",
            {"left": RUN_ID, "right": "1c7f3d2e-69b5-4a3c-8e64-1a7a4d2a8b21"},
            after=("control_fork_prepare",),
        ),
    ),
)

CONTROL_FORK_CHOOSE = OperationSpec(
    name="control_fork_choose",
    title="Choose a line of a fork",
    today="choose_line",
    mode="act",
    request=LineChoice,
    reply=ForkReply,
    callers=PERSON,
    person_only=True,
    needs=("fresh_passkey",),
    signed_on_page=True,
    surfaces=PAGE,
    summary="Choose a destination at the displayed generation and wake its waiting work.",
    field_notes={
        "group": "The fork group.",
        "destination": "The line (a run) to continue with.",
        "expected_generation": "The group's generation you were shown.",
    },
    constraints={
        "expected_generation": (POSITIVE_INT32,),
    },
    effect="starts_work",
    refuses=("TARGET_UNAVAILABLE", "TARGET_CHANGED"),
    render=make_receipt_renderer("Line choice"),
    resource=("fork_group", "group"),
    stores=("functions.choose_fork_line",),
    services=("temporal",),
    repeat=Repeat(
        "state",
        "The group has moved to the next generation; the old one no longer matches.",
        verified=False,
    ),
    completion=LATER,
    features=FEATURES,
)

CONTROL_FORK_START = OperationSpec(
    name="control_fork_start",
    title="Start a prepared fork",
    today="fork_at_point",
    mode="act",
    request=ForkStart,
    reply=ForkReply,
    callers=PERSON,
    person_only=True,
    needs=("fresh_passkey",),
    signed_on_page=True,
    surfaces=PAGE,
    summary="Start the approved destinations of the displayed fork as one reserved group.",
    field_notes={
        "plan_ref": "The plan control_fork_prepare stored.",
        "plan_hash": "That plan's hash, as you were shown it.",
        "destinations": "1 to 16 lines to start, each "
        "`{name, run_id, configuration_hash, diff_hash}`.",
    },
    constraints={
        "plan_hash": (SHA256_HASH,),
        "destinations": (Length(1, FORK_LINES_MOST, "items"),),
    },
    effect="starts_work",
    refuses=(
        "TARGET_UNAVAILABLE",
        "TARGET_CHANGED",
        "CONTENT_CONFLICT",
        "ACT_INVALID",
        "FORK_POINT_UNAVAILABLE",
        "FUNDING_REQUIRED",
    ),
    render=make_receipt_renderer("Fork", ("control_fork_compare left=<run> right=<run>",)),
    resource=("fork_plan", "plan_ref"),
    stores=("functions.fork_group_start",),
    services=("custody", "temporal"),
    repeat=Repeat(
        "state", "The contract function reserves a group once for a plan.", verified=False
    ),
    completion=LATER,
    features=FEATURES,
)

# ---------------------------------------------------------------- takeover

_WORKSPACE_NOTES = {"target": TARGET_NOTE, "sandbox": "The paused unit's sandbox."}

CONTROL_TAKEOVER_BEGIN = OperationSpec(
    name="control_takeover_begin",
    title="Take over a paused workspace",
    today="begin_takeover",
    mode="act",
    request=Takeover,
    reply=PersonReply,
    callers=PERSON,
    person_only=True,
    needs=("self", "fresh_passkey"),
    signed_on_page=True,
    surfaces=PAGE,
    summary="Acquire the paused workspace and fence its previous capability.",
    field_notes={
        **_WORKSPACE_NOTES,
        "expected_epoch": "The workspace's capability epoch you were shown.",
        "pause_ref": "The pause that holds the unit.",
    },
    constraints={
        **TARGET_LIMITS,
        "expected_epoch": (POSITION,),
        "pause_ref": (Length(1, PAUSE_REF_CHARS),),
    },
    effect="destructive",
    refuses=("TAKEOVER_UNAVAILABLE", "TARGET_UNAVAILABLE"),
    render=make_receipt_renderer("Takeover"),
    resource=("sandbox", "sandbox"),
    stores=("functions.sandbox_transfer",),
    services=("notebook",),
    repeat=Repeat(
        "state",
        "The transfer is a recorded state machine; a repeat reads where it is.",
        verified=False,
    ),
    features=FEATURES,
)

CONTROL_TAKEOVER_SHOW = OperationSpec(
    name="control_takeover_show",
    title="Inspect a workspace takeover",
    today="inspect_takeover",
    mode="read",
    request=Workspace,
    reply=PersonReply,
    callers=PERSON,
    person_only=True,
    needs=("self",),
    surfaces=frozenset({"api", "page"}),
    summary="Read the capability epoch and transfer receipt of one authorized workspace.",
    field_notes=_WORKSPACE_NOTES,
    constraints=TARGET_LIMITS,
    effect="reads",
    refuses=("TAKEOVER_UNAVAILABLE", "TARGET_UNAVAILABLE"),
    render=make_receipt_renderer("Workspace"),
    resource=("sandbox", "sandbox"),
    stores=("functions.sandbox_transfer",),
    services=("notebook",),
    features=FEATURES,
)

CONTROL_TAKEOVER_RETURN = OperationSpec(
    name="control_takeover_return",
    title="Return a workspace to its agent",
    today="return_takeover",
    mode="act",
    request=TakeoverReturn,
    reply=PersonReply,
    callers=PERSON,
    person_only=True,
    needs=("self", "fresh_passkey"),
    signed_on_page=True,
    surfaces=PAGE,
    summary="Return the selected file and resume its matching workspace pause.",
    field_notes={
        **_WORKSPACE_NOTES,
        "expected_epoch": "The workspace's capability epoch you were shown.",
        "handoff": "The takeover you are ending.",
        "filename": "The file you are handing back.",
        "digest": "That file's sha256 hash.",
    },
    constraints={
        **TARGET_LIMITS,
        "expected_epoch": (POSITION,),
        "filename": (SHORT_NAME,),
        "digest": (SHA256_HASH,),
    },
    effect="starts_work",
    refuses=("TAKEOVER_UNAVAILABLE", "TARGET_UNAVAILABLE"),
    render=make_receipt_renderer("Takeover return"),
    resource=("sandbox", "sandbox"),
    stores=("functions.sandbox_transfer", "functions.record_blob"),
    services=("notebook", "custody", "temporal"),
    repeat=Repeat(
        "state",
        "The transfer is a recorded state machine; a repeat reads where it is.",
        verified=False,
    ),
    completion=LATER,
    features=FEATURES,
)

SPECS = (
    CONTROL_COMMAND,
    CONTROL_COMMAND_SHOW,
    CONTROL_ADD_CONTEXT,
    CONTROL_STOP,
    CONTROL_EXTEND_LIMIT,
    CONTROL_PROBE_EFFECT,
    CONTROL_RETRY_AGENT,
    CONTROL_BUDGET,
    CONTROL_ANSWER,
    CONTROL_REVIEW_RESOLVE,
    CONTROL_REVIEW_EDIT,
    CONTROL_REVIEW_PREVIEW,
    CONTROL_EDIT_OUTPUT,
    CONTROL_FORK_PREPARE,
    CONTROL_FORK_COMPARE,
    CONTROL_FORK_CHOOSE,
    CONTROL_FORK_START,
    CONTROL_TAKEOVER_BEGIN,
    CONTROL_TAKEOVER_SHOW,
    CONTROL_TAKEOVER_RETURN,
)
