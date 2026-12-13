"""Drive a scheduler step from a consistent snapshot and commit its work list."""

import json
from collections.abc import Callable
from dataclasses import asdict, fields, replace
from datetime import datetime, timedelta
from functools import lru_cache
from time import monotonic_ns
from typing import Any, cast

from mission_control.application.engine.loop_plan import body_plan
from mission_control.application.engine.map_expansion import (
    MapCustody,
    instance_inputs,
    prepare_expansions,
)
from mission_control.application.engine.planned_graph import hydrated_graph
from mission_control.application.launch.launch_rows import LaunchScope
from mission_control.application.ports.run_ledger_port import (
    AppliedWork,
    LedgerRefusal,
    RunLedgerPort,
    TickRecord,
)
from mission_control.application.run.knowledge_port import KnowledgeFailure
from mission_control.application.run.knowledge_stage import KnowledgeStage
from mission_control.domain.engine.canonical_json import (
    Hash,
    decode_value,
    hash_bytes,
    hash_canonical,
)
from mission_control.domain.engine.compiler.compile_types import Address, GraphIR
from mission_control.domain.engine.engine_errors import PlanError, SchedulerVersionUnserved
from mission_control.domain.engine.scheduler.activation import classify
from mission_control.domain.engine.scheduler.decisions import Admit, Decide, DecidedView, Step
from mission_control.domain.engine.scheduler.instances import graph_for_instances
from mission_control.domain.engine.scheduler.map_controller import member_rows
from mission_control.domain.engine.scheduler.scheduler import Scheduler, list_served_versions
from mission_control.domain.engine.scheduler.state import TickInputs
from mission_control.domain.engine.sealed_plan import SealedPlan, seal_plan
from mission_control.domain.engine.temporal_names import (
    derive_run_workflow_id,
    derive_scope_workflow_id,
)
from mission_control.domain.engine.unit_wire import (
    RunInput,
    TickInput,
    UnitRef,
    UnitStart,
    WorkList,
)
from mission_control.domain.json_value import JsonValue
from mission_control.domain.surface.edge_types import TenantId


class RunUnknown(Exception):
    pass


class RunNotActive(Exception):
    pass


@lru_cache(maxsize=128)
def _graph(digest: Hash, text: str) -> GraphIR:
    if hash_bytes(text.encode()) != digest:
        raise PlanError("sealed graph hash mismatch")
    return cast(GraphIR, decode_value(GraphIR, {**json.loads(text), "hash": digest}))


def _work_list(run: RunInput, scope_id: str, work: AppliedWork) -> WorkList:
    def unit(address: str, attempt: int) -> UnitRef:
        return UnitRef(run.tenant, run.application, run.run_id, address, attempt)

    starts = tuple(
        UnitStart(unit(a, n), kind, plan, config, scope_id, turns)
        for a, n, kind, plan, config, turns in work.start
    )
    return WorkList(
        starts,
        tuple(unit(a, n) for a, n in work.cancel),
        (),
        (),
        work.next_wake,
        work.ended,
        work.more,
        tuple(replace(run, prefix=prefix) for prefix in work.scopes),
    )


class Tick:
    def __init__(
        self,
        ledger: RunLedgerPort,
        scheduler: Scheduler,
        installation: str,
        clock: Callable[[], datetime],
        custody: MapCustody | None = None,
        knowledge: KnowledgeStage | None = None,
    ) -> None:
        self.ledger = ledger
        self.scheduler = scheduler
        self.installation = installation
        self.clock = clock
        self.custody = custody
        self.knowledge = knowledge

    async def _writer_agrees(self, unit: UnitRef, reader: SealedPlan) -> bool:
        entries = {entry.binding: entry for entry in reader.entries}
        for name, covered in (reader.handoff_checks or {}).items():
            expected = {
                (s.unit, s.output, s.source_attempt, s.revision_id)
                for key in covered
                for s in entries[key].sources
                if s.hash
            }
            for notes in entries[name].sources:
                if not notes.hash:
                    continue
                if notes.unit is None or notes.source_attempt is None:
                    return False
                source = replace(unit, address=notes.unit, attempt=notes.source_attempt)
                stored = await self.ledger.unit_plan(source)
                writer = cast(
                    SealedPlan, decode_value(SealedPlan, {**stored.plan, "hash": stored.plan_hash})
                )
                selected = {
                    (s.unit, s.output, s.source_attempt, s.revision_id)
                    for entry in writer.entries
                    for s in entry.sources
                    if s.hash
                }
                if (
                    not writer.handoff
                    or writer.handoff.recipient != unit.address
                    or selected != expected
                ):
                    return False
        return True

    async def run(self, inp: TickInput) -> WorkList:
        run = inp.run
        scope = LaunchScope(TenantId(run.tenant), run.application)
        workflow_id = derive_run_workflow_id(self.installation, run.application, run.run_id)
        scope_id = derive_scope_workflow_id(workflow_id, run.prefix)
        stored = await self.ledger.tick_reply(scope, inp.tick_id)
        if stored is not None:
            return _work_list(run, scope_id, stored)
        now = self.clock()
        await self.ledger.clear_hint(scope, run.run_id, run.prefix)
        capacity = await self.ledger.read_capacity()
        values = await self.ledger.sealed_values(scope, run.run_id)
        if values is None:
            raise RunUnknown
        sealed, graph_text, inputs = values
        if sealed.scheduler not in list_served_versions():
            raise SchedulerVersionUnserved(sealed.scheduler)
        base_graph = _graph(sealed.graph_hash, graph_text)
        for moved in range(3):
            before_load = monotonic_ns()
            state = await self.ledger.load_state(scope, run.run_id, run.prefix)
            after_load = monotonic_ns()
            if state is None:
                raise RunUnknown
            if state.run_status == "pending":
                raise RunNotActive
            woke = tuple("reconcile" if w == "timer" and not state.timers else w for w in inp.woke)
            graph = base_graph
            dynamic = sealed.scheduler in ("scheduler@3", "scheduler@4")
            if dynamic and self.custody is not None:
                graph = await hydrated_graph(base_graph, state, self.custody, scope.tenant)
            stages = graph
            selected_inputs = inputs
            expansions = {}
            if dynamic:
                stages = graph_for_instances(graph, state.units)
                selected_inputs = instance_inputs(inputs, state)
                if self.custody is not None:
                    expansions = await prepare_expansions(
                        scope.tenant,
                        graph,
                        state,
                        self.custody,
                        sealed.scope_width,
                        selected_inputs,
                    )
            if state.run_status == "ended":
                view = DecidedView(state.units, state.edge_outcomes, state.accepted_heads)
                step = Step((), None, state.run_result, False, view)
            else:
                step = self.scheduler.step(
                    graph,
                    state,
                    TickInputs(now, woke, capacity, sealed, frozenset(selected_inputs), expansions),
                )
            plans = []
            decisions = list(step.decisions)
            for index, decision in enumerate(step.decisions):
                if isinstance(decision, Admit):
                    stage = stages.stages[decision.address]
                    incoming = classify(stage, stages, step.view.units, step.view.edge_outcomes)
                    origin = None
                    workspace = stage.kind_fields.get("workspace")
                    if isinstance(workspace, dict) and sealed.scheduler != "scheduler@1":
                        parent, separator, _ = stage.address.rpartition("/")
                        source = Address(parent + separator + workspace["continue"])
                        predecessor = step.view.units[source]
                        if predecessor.status != "accepted":
                            raise PlanError("workspace predecessor was not accepted")
                        origin = await self.ledger.workspace_snapshot(
                            scope, run.run_id, source, predecessor.attempt
                        )
                        if origin is None:
                            raise PlanError("accepted workspace has no snapshot")
                    per_inputs = selected_inputs
                    inventory = None
                    if "knowledge_scope" in stage.kind_fields:
                        ref = UnitRef(
                            run.tenant,
                            run.application,
                            run.run_id,
                            decision.address,
                            decision.attempt,
                        )
                        try:
                            if self.knowledge is None or sealed.scheduler != "scheduler@4":
                                raise KnowledgeFailure("KNOWLEDGE_UNAVAILABLE")
                            previous_inventory = None
                            if ref.attempt > 1:
                                previous_inventory = (
                                    await self.ledger.unit_plan(
                                        replace(ref, attempt=ref.attempt - 1)
                                    )
                                ).plan.get("knowledge")
                                if not previous_inventory:
                                    raise KnowledgeFailure("KNOWLEDGE_PRIOR_PLAN")
                            prepared = await self.knowledge.prepare(
                                ref, stage, sealed.graph_hash, previous_inventory
                            )
                            stage = prepared.stage
                            per_inputs = {**selected_inputs, **prepared.inputs}
                            inventory = prepared.record
                        except KnowledgeFailure as exc:
                            if exc.retryable:
                                raise
                            decisions[index] = Decide(
                                decision.address,
                                decision.attempt - 1,
                                "wait",
                                "rejected",
                                True,
                                "person",
                                "knowledge_unavailable",
                                "wait",
                                None,
                                None,
                                (),
                                {},
                                None,
                                None,
                                witness={"cause": "knowledge_unavailable", "code": exc.code},
                            )
                            continue
                    plan = seal_plan(
                        stage,
                        decision,
                        incoming,
                        step.view.accepted_heads,
                        per_inputs,
                        check_input_presence=sealed.scheduler != "scheduler@1",
                        source_attempts={a: u.attempt for a, u in step.view.units.items()}
                        if sealed.scheduler != "scheduler@1"
                        else None,
                        graph_stages=stages.stages if sealed.scheduler != "scheduler@1" else None,
                        workspace_source=origin,
                        describe_inputs=stage.kind == "agent" and sealed.scheduler == "scheduler@4",
                    )
                    if inventory is not None:
                        plan = replace(plan, knowledge=inventory)
                    if stage.kind == "loop":
                        summary = cast(dict[str, Any], state.units[decision.address].expansion)
                        plan = replace(
                            plan, loop_selection=summary["exports"], loop_history=summary["history"]
                        )
                    elif stage.kind == "map":
                        members = member_rows(
                            state.units[decision.address],
                            step.view,
                            fenced_cancellations=sealed.scheduler == "scheduler@4",
                        )
                        projections = {
                            o.name: o.form for o in stage.outputs if o.name.startswith("results.")
                        }
                        plan = replace(
                            plan, map_members=tuple(members), map_projections=projections
                        )
                    elif stage.kind == "subgraph":
                        exports = {}
                        for export in cast(list[dict[str, str]], stage.kind_fields["exports"]):
                            child, _, output = export["from"].partition(".")
                            child_address = Address(f"{stage.address}/{child}")
                            head = step.view.accepted_heads[child_address, output]
                            exports[export["output"]] = {
                                **asdict(head),
                                "attempt": step.view.units[child_address].attempt,
                                "form": next(
                                    o.form for o in stage.outputs if o.name == export["output"]
                                ),
                            }
                        contracts = (state.units[decision.address].expansion or {}).get("contracts")
                        plan = replace(
                            plan, subgraph_exports=exports, subgraph_contracts=cast(Any, contracts)
                        )
                    if stage.kind == "agent" and dynamic:
                        hosts: dict[str, dict[str, Hash]] = {}
                        map_collections = set()
                        parent, _, key = stage.address.rpartition("/")
                        for address, peer in stages.stages.items():
                            over = peer.kind_fields.get("over")
                            if (
                                peer.kind == "map"
                                and address.rpartition("/")[0] == parent
                                and isinstance(over, str)
                                and over.partition(".")[0] == key
                            ):
                                map_collections.add(over.partition(".")[2])
                            if peer.kind != "subgraph" or address.rpartition("/")[0] != parent:
                                continue
                            producer, _, output = str(
                                peer.kind_fields.get("graph_from", "")
                            ).partition(".")
                            if producer == key and (
                                digest := state.units[address].configuration_hash
                            ):
                                hosts.setdefault(output, {})[address] = digest
                        if hosts:
                            plan = replace(plan, fragment_hosts=hosts)
                        if map_collections:
                            plan = replace(plan, map_collections=tuple(sorted(map_collections)))
                        plan = await body_plan(
                            self.ledger,
                            scope,
                            UnitRef(
                                run.tenant,
                                run.application,
                                run.run_id,
                                decision.address,
                                decision.attempt,
                            ),
                            plan,
                            stage,
                            stages,
                            state,
                        )
                        variant = (state.units[decision.address].expansion or {}).get(
                            "fork_variant"
                        )
                        if isinstance(variant, dict):
                            plan = replace(plan, fork_variant=variant)
                        review_source = any(
                            peer.kind == "checkpoint"
                            and any(
                                edge.source == stage.address and "/packet/" in edge.where
                                for edge in peer.incoming
                            )
                            for peer in stages.stages.values()
                        )
                        if review_source:
                            plan = replace(plan, review_source=True, collect_workspace=True)
                            review = (state.units[decision.address].expansion or {}).get("review")
                            if isinstance(review, dict):
                                prior = cast(dict[str, Any], review["prior"])
                                review_workspace = None
                                if review["kind"] == "revise":
                                    review_workspace = await self.ledger.workspace_snapshot(
                                        scope, run.run_id, decision.address, prior["attempt"]
                                    )
                                    if review_workspace is None:
                                        raise PlanError(
                                            "review continuation lacks its frozen workspace"
                                        )
                                    previous = await self.ledger.unit_plan(
                                        UnitRef(
                                            run.tenant,
                                            run.application,
                                            run.run_id,
                                            decision.address,
                                            prior["attempt"],
                                        )
                                    )
                                    prior_review = previous.plan.get("review_feedback")
                                    if isinstance(prior_review, dict):
                                        review = {
                                            **review,
                                            "earlier_feedback": [
                                                *cast(
                                                    list[JsonValue],
                                                    prior_review.get("earlier_feedback", []),
                                                ),
                                                prior_review["feedback"],
                                            ],
                                        }
                                if review.get("kind") == "redo" and review.get("clean"):
                                    review = {k: v for k, v in review.items() if k != "prior"}
                                plan = replace(
                                    plan, review_feedback=review, workspace_source=review_workspace
                                )
                    if (
                        stage.kind in {"map", "loop", "subgraph"}
                        or plan.loop_round
                        or plan.knowledge
                        or plan.fragment_hosts
                        or plan.map_collections
                        or plan.review_source
                        or plan.fork_variant
                    ):
                        plan = replace(
                            plan,
                            hash=hash_canonical(
                                {
                                    f.name: getattr(plan, f.name)
                                    for f in fields(plan)
                                    if f.name != "hash"
                                    and not (
                                        f.metadata.get("omit_default")
                                        and getattr(plan, f.name) == f.default
                                    )
                                }
                            ),
                        )
                    unit = UnitRef(
                        run.tenant, run.application, run.run_id, decision.address, decision.attempt
                    )
                    if await self._writer_agrees(unit, plan):
                        plans.append(plan)
                    else:
                        decisions[index] = Decide(
                            decision.address,
                            decision.attempt - 1,
                            "wait",
                            "rejected",
                            True,
                            "person",
                            "handoff_revision_mismatch",
                            "wait",
                            None,
                            None,
                            (),
                            {},
                            None,
                            None,
                            witness={
                                "cause": "handoff_revision_mismatch",
                                "reader_plan": plan.hash,
                            },
                        )
            step = replace(step, decisions=tuple(decisions))
            wake = now + timedelta(seconds=sealed.reconcile_interval_s)
            record = TickRecord(
                woke,
                now,
                (after_load - before_load) // 1_000_000,
                (monotonic_ns() - after_load) // 1_000_000,
                len(state.units),
                moved,
                min(wake, step.next_wake) if step.next_wake else wake,
            )
            try:
                applied = await self.ledger.apply_decisions(
                    scope,
                    run.run_id,
                    run.prefix,
                    inp.tick_id,
                    state.position,
                    step,
                    plans,
                    record,
                    sealed,
                )
            except LedgerRefusal as error:
                if error.code != "HEAD_MOVED":
                    raise
            else:
                return _work_list(run, scope_id, applied)
        return WorkList((), (), (), (), now, None, True)
