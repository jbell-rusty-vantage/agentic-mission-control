"""Define the run subscription vocabulary used by RunReader and the client generator.

Only the two position-owning sources enter this projection. The application
publishes their common metadata alongside the generated SQL allowlist. A new
owner or disclosure policy needs a new projection revision.
"""

from dataclasses import dataclass
from typing import Literal

PROTOCOL = "mc.subscription/1"
PROJECTION = "run/1"
POLICY = "person-descriptors/1"
SUBMITTER_POLICY = "submitter-status/1"
RETENTION = "run-history/1"
HEADS = ("outline", "activity", "trail", "checklist", "agents", "meters", "grid", "since")
MAX_BYTES = 1_048_576
CONTROL_BYTES = 4096


@dataclass(frozen=True)
class RunFact:
    """One committed fact. The source determines the closed payload schema."""

    kind: str
    meaning: str
    source: Literal["record_change", "run_journal"] = "run_journal"
    legacy: bool = True


FACTS = (
    RunFact("entry.opened", "The record writer opened this entry.", "record_change"),
    RunFact("entry.closed", "The writer closed or abandoned this entry.", "record_change"),
    RunFact("launch.waiting", "The launch is waiting on a decision."),
    RunFact("launch.decided", "The launch received an answer. Its outcome is separate."),
    RunFact("run.started", "The engine started this run."),
    RunFact("run.ended", "The run ended. A publication can still be pending."),
    RunFact("run.stop_requested", "The engine received a stop request."),
    RunFact("stage.ready", "The scheduler marked this stage ready."),
    RunFact("stage.admitted", "The scheduler admitted this attempt."),
    RunFact("stage.waiting", "This stage entered a wait."),
    RunFact("stage.paused", "This stage paused."),
    RunFact("stage.resumed", "This stage resumed."),
    RunFact("stage.skipped", "The scheduler skipped the stage."),
    RunFact("stage.accepted", "The engine accepted the stage result."),
    RunFact("stage.rejected", "The engine rejected the stage result."),
    RunFact("stage.failed", "The stage failed."),
    RunFact("stage.cancelled", "The stage was cancelled."),
    RunFact("stage.invalidated", "The previous stage result lost validity."),
    RunFact("command.accepted", "The command owner recorded a receipt."),
    RunFact("command.claimed", "A driver claimed the command."),
    RunFact("command.applied", "The command owner recorded application."),
    RunFact("command.refused", "The command owner recorded refusal."),
    RunFact("request.opened", "The stage opened a request."),
    RunFact("request.answered", "An answer was recorded."),
    RunFact("subagent.spawn", "The engine recorded a child launch."),
    RunFact("subagent.native_spawn", "The adapter recorded provider-native spawning."),
    RunFact("subagent.begin", "The child began a session."),
    RunFact("subagent.exchange_replied", "A reply completed the exchange."),
    RunFact("subagent.ask_back", "The child requested clarification."),
    RunFact("subagent.send", "A message entered the child exchange."),
    RunFact("subagent.report", "The child sent its report."),
    RunFact("subagent.closed", "The child session closed."),
    RunFact("subagent.relayed", "The broker relayed a message."),
    RunFact("approval.revoked", "The person revoked an approval.", legacy=False),
    RunFact("agent.retry_requested", "The sponsor requested another attempt.", legacy=False),
    RunFact("container.limit_extended", "The owner extended a container limit.", legacy=False),
    RunFact("review.resolved", "A reviewer resolved a checkpoint round.", legacy=False),
    RunFact("takeover.revoking_agent", "The owner began revoking agent access.", legacy=False),
    RunFact("takeover.held", "The person took control of the workspace.", legacy=False),
    RunFact("takeover.returned", "The person returned the workspace.", legacy=False),
    RunFact("output.edited", "A reviewed revision replaced its parent.", legacy=False),
    RunFact("budget.waiting", "The budget owner held the attempt.", legacy=False),
    RunFact("budget.released", "The budget owner released the wait.", legacy=False),
    RunFact("budget.readmitted", "The attempt regained admission.", legacy=False),
    RunFact("effect.prepared", "The owner prepared an effect.", legacy=False),
    RunFact("effect.probe_requested", "The owner requested reconciliation.", legacy=False),
    RunFact("effect.confirmed", "The effect owner recorded confirmation.", legacy=False),
)

KINDS = frozenset(fact.kind for fact in FACTS)
ENTRY_KINDS = frozenset(fact.kind for fact in FACTS if fact.source == "record_change")
STATUS_KINDS = KINDS - ENTRY_KINDS
# A submitting agent may follow transitions and waits without observing command or record traffic.
SUBMITTER_KINDS = frozenset(
    kind
    for kind in STATUS_KINDS
    if kind.startswith(("launch.", "run.", "stage.", "request.", "review.", "budget.", "takeover."))
    or kind == "approval.revoked"
)

# Protocol control messages have no journal position. They cannot enter a reducer as facts.
CONTROLS = ("snapshot", "changes", "gap", "behind", "resync", "ack")

# The projection is closed. Question marks mark optional fields. A new
# descriptor field must be added to the SQL allowlist and reviewed here.
PAYLOADS = {
    "record_change": {
        "address": "string",
        "entry": "string",
        "type": "string",
        "state": '"open" | "closed" | "abandoned"',
        "attempt": "number",
        "session": "number",
        "generation": "number",
        "reopened": "number",
        "abandoned?": '"worker_lost" | "interrupted" | "session_failed" | "stopped" | "superseded"',
        "filled_in?": "boolean",
        "output?": "{ name: string; revision: number; id: string }",
        "usage?": "{ quantity: string; usd: string }",
    },
    "run_journal": {
        "address": "string",
        "attempt": "number",
        "command?": "string",
        "generation?": "number",
        "exchange?": "number",
        "revision?": "string",
        "parent?": "string",
    },
}

EXAMPLES = {
    "record_change": {
        "address": "check/attempt:1/session:1",
        "entry": "00000000-0000-0000-0000-000000000001",
        "type": "tool_call",
        "state": "open",
        "attempt": 1,
        "session": 1,
        "generation": 1,
        "reopened": 0,
        "filled_in": False,
    },
    "run_journal": {"address": "check", "attempt": 1},
}
