"""Compose the stage instruction and provider defaults from a sealed plan."""

from dataclasses import dataclass
from typing import cast

from mission_control.domain.agents.agent_configuration import WorkerConfiguration, standing_text
from mission_control.domain.context.stage_brief import stage_brief
from mission_control.domain.engine.canonical_json import Hash, decode_value, write_canonical
from mission_control.domain.engine.review_assessment import judge_brief
from mission_control.domain.engine.sealed_plan import SealedPlan, WorkspaceSource
from mission_control.domain.engine.unit_wire import SealedPlanRow
from mission_control.domain.sandbox.schema_workspace import TOOL_NAME as SCHEMA_TOOL


@dataclass(frozen=True)
class Composition:
    standing: str
    tools: tuple[str, ...]
    window_trigger: int | None
    offload_size: int | None
    hash: Hash
    verified_delivery: bool = False
    loop_origins: tuple[WorkspaceSource, ...] = ()


def compose_step_two(config: WorkerConfiguration, plan: SealedPlanRow) -> Composition:
    verified = plan.plan.get("verified_delivery") is True
    tools: tuple[str, ...] = ()
    standing = standing_text(config)
    origins: tuple[WorkspaceSource, ...] = ()
    if verified:
        sealed = cast(SealedPlan, decode_value(SealedPlan, {**plan.plan, "hash": plan.plan_hash}))
        if sealed.context_version == 1:
            standing += "\n\n" + stage_brief(config, sealed)
        brief = judge_brief(config, sealed)
        if sealed.loop_round:
            turn = sealed.loop_round
            origins = turn.origins
            standing += (
                f"\n\nLoop {turn.iteration} of {turn.cap}. "
                f"Logical session {turn.logical_session} ({turn.mode})."
            )
            if turn.previous:
                standing += (
                    "\nPrior round feedback and selected revisions\n"
                    + write_canonical(turn.previous).decode()
                )
        if sealed.fork_variant:
            diff = sealed.fork_variant.get("diff")
            if isinstance(diff, dict):
                for key in ("instruction", "message"):
                    if isinstance(diff.get(key), str):
                        standing += "\n\n" + str(diff[key])
        if sealed.review_feedback:
            if sealed.workspace_source:
                origins = (*origins, sealed.workspace_source)
            standing += (
                "\n\nSigned checkpoint response and selected revision\n"
                + write_canonical(sealed.review_feedback).decode()
            )
        if brief is not None:
            standing += (
                "\n\nJudge only the sealed subject. Submit your findings in stated.assessment.\n"
            )
            standing += "JUDGE_BINDINGS " + write_canonical(brief).decode("utf-8")
        if any(
            s.placement == "reference" and s.hash for entry in sealed.entries for s in entry.sources
        ):
            tools = ("open_reference",)
        if sealed.handoff is not None:
            tools += ("read_source_transcript",)
            if sealed.handoff.brief:
                standing += (
                    "\n\nReceiving stage and sealed source selection\n" + sealed.handoff.brief
                )
    sandbox = getattr(config, "sandbox", None)
    schema = getattr(sandbox, "schema_workspace", None)
    if schema is not None and schema.mode == "tool":
        tools += (SCHEMA_TOOL,)
    window = getattr(config, "window", None)
    return Composition(
        standing,
        tools,
        window.working_window if window else None,
        window.offload_size if window else 20_000,
        plan.plan_hash,
        verified,
        origins,
    )
