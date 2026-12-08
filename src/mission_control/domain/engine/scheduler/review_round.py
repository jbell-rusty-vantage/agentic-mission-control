"""Freeze the checked revisions shown to the reviewer at a single scheduler cutoff."""

from dataclasses import asdict
from typing import cast

from mission_control.domain.engine.canonical_json import hash_canonical
from mission_control.domain.engine.compiler.compile_types import GraphStage
from mission_control.domain.engine.scheduler.decisions import Decide
from mission_control.domain.engine.scheduler.state import RunState, UnitView


def open_round(stage: GraphStage, unit: UnitView, state: RunState) -> Decide | None:
    entries = []
    for index, binding in enumerate(cast(list[str], stage.kind_fields["packet"])):
        _, _, output = binding.partition(".")
        source = next(
            (edge.source for edge in stage.incoming if edge.where.endswith(f"/packet/{index}")),
            None,
        )
        if source is None or state.units[source].status != "accepted":
            return None
        head = state.accepted_heads.get((source, output))
        if head is None or head.revision_id is None:
            return None
        entries.append({**asdict(head), "binding": binding, "attempt": state.units[source].attempt})
    previous = unit.expansion or {}
    packet = {
        "run": str(state.run_id),
        "address": unit.address,
        "round": previous.get("review_round", 1),
        "cutoff": state.position,
        "entries": entries,
        "reviewers": stage.kind_fields.get("reviewers", []),
        "second_person": stage.kind_fields.get("second_person", False),
        "rejudge_edit": stage.kind_fields.get("rejudge_edit", False),
    }
    if prior := previous.get("prior_packet"):
        packet["prior_packet"] = prior
    return Decide(
        unit.address,
        unit.attempt,
        "wait",
        "waiting",
        False,
        "person",
        "checkpoint_review",
        "wait",
        None,
        None,
        (),
        {},
        None,
        None,
        witness={"packet": packet, "packet_hash": hash_canonical(packet)},
    )
