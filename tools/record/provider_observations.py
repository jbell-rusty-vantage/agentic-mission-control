"""Project saved, authorized observations locally, outside the MC command and settlement paths.

The caller must select the runtime by its installed origin, never by the model name. A trail
belongs to one reader, one installation and one retained source. Discard it on an access
change. Source handles, tool arguments, deltas and checkpoint contents stay out of summaries.
"""

import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass, field

DIRECT = {
    "response.created": "openai.response.created",
    "response.output_text.delta": "openai.text.delta",
    "response.function_call_arguments.delta": "openai.arguments.delta",
    "response.function_call_arguments.done": "openai.arguments.done",
    "response.completed": "openai.response.completed",
    "response.incomplete": "openai.response.incomplete",
    "response.failed": "openai.response.failed",
    "error": "openai.stream.error",
}
RECEIPTS = {
    "received": "openai.turn.received",
    "pending_or_unknown": "openai.turn.uncertain",
    "rejected": "openai.turn.rejected",
}
DEEP = {
    "session_started": "deep_agents.session_started",
    "model_call": "deep_agents.model_call",
    "tool_call": "deep_agents.tool_call",
    "message": "deep_agents.message",
    "subagent_call": "deep_agents.task_call",
    "point": "deep_agents.checkpoint",
    "session_ended": "deep_agents.session_ended",
    "turn_ended": "deep_agents.turn_ended",
}


@dataclass(frozen=True)
class Observation:
    """A scoped reference to a native record. This is never an MC journal fact."""

    occurrence: str
    origin: str
    pin: str
    kind: str
    state: str
    lane: str
    namespace: str | None


@dataclass
class Trail:
    """Derive read-only summaries, checking repeat deliveries against the private source."""

    _key: bytes = field(default_factory=lambda: secrets.token_bytes(32), repr=False)
    _rows: dict[str, tuple[str, Observation]] = field(default_factory=dict, repr=False)

    def _ref(self, parts: object) -> str:
        data = json.dumps(parts, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()
        return hmac.new(self._key, data, hashlib.sha256).hexdigest()

    def _save(self, row: Observation, native: dict) -> Observation:
        item = self._ref(native), row
        if self._rows.setdefault(row.occurrence, item) != item:
            raise ValueError("Conflicting native occurrence")
        return row

    def response(self, sdk: str, session: str, step: str, event: dict) -> Observation:
        """Observe an operator's Responses stream. A terminal event is distinct from a receipt.

        Args:
            sdk: Installed SDK version.
            session: Local operator session.
            step: Immutable reserved turn in this session.
            event: Native event with a sequence number, or journal row with a state.
        """
        lane = self._ref(("direct", session, step))
        seq: str | int
        if "type" in event:
            seq = event.get("sequence_number", -1)
            if type(seq) is not int or seq < 0:
                raise ValueError("Missing native sequence")
            kind = DIRECT.get(event["type"], "provider.unknown")
            state = "observed"
        else:
            seq = "journal"
            if event.get("call") != "responses.create" or event.get("sdk", sdk) != sdk:
                raise ValueError("Wrong direct receipt")
            if event.get("state") not in RECEIPTS:
                raise ValueError("Unknown journal disposition")
            kind = RECEIPTS[event["state"]]
            state = event.get("status", "unobserved")
            if state not in {"completed", "failed", "incomplete", "unobserved"}:
                state = "other"
        occurrence = self._ref((lane, seq))
        return self._save(
            Observation(occurrence, "direct_openai", sdk, kind, state, lane, None), event
        )

    def deep(self, pin: str, run_id: str, entry: dict) -> Observation | None:
        """Observe one retained Deep Agents entry at its recorded lifecycle boundary.

        Args:
            pin: Exact admitted Deep Agents version from the sealed plan.
            run_id: Authorized run identity.
            entry: Entry with its native session address, version and recorded state.
        """
        name = entry["kind"]
        if name not in DEEP:
            return None
        kind = DEEP[name] if entry["kind_version"] == 1 else "provider.unknown"
        address, sep, ordinal = entry["address"].rpartition("/entry:")
        if not sep or not ordinal.isdecimal() or not address:
            raise ValueError("Missing session address")
        lane = self._ref(("deep", run_id, address))
        state = entry["state"]
        if state not in {"open", "closed", "abandoned"}:
            raise ValueError("Invalid entry state")
        occurrence = self._ref((lane, ordinal, entry["reopened"], state))
        facts = entry.get("facts") or {}
        namespace = facts.get("namespace")
        if name == "point" and entry["kind_version"] == 1:
            namespace = (facts.get("handle") or {}).get("checkpoint_ns")
            if facts.get("kind") != "provider_checkpoint" or state != "closed":
                kind = "deep_agents.point"
        branch = None if namespace is None else self._ref((lane, namespace))
        return self._save(
            Observation(occurrence, "deep_agents", pin, kind, state, lane, branch), entry
        )
