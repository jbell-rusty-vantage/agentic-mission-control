from __future__ import annotations

import asyncio
import json
import os
import sys
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from typing import Any, Protocol, cast
from uuid import uuid4

from biotech_mission_adapters.application.web_research.web_research_semantic_binding import (
    REQUIRED_SELECTED_IDENTITIES,
)
from mission_control.adapters.capabilities.capability_embeddings import (
    OpenAICapabilityEmbeddingAdapter,
)
from mission_control.adapters.capabilities.mcp_registry import (
    HttpxMCPRegistryRunner,
    MCPRegistryAdapter,
)
from mission_control.adapters.capabilities.npx_skills_discovery import (
    AsyncioSkillDiscoverySubprocessRunner,
    NpxSkillsDiscoveryAdapter,
)
from mission_control.adapters.postgres.capability.capability_search_generation_repository import (
    PostgresProjectionGenerationRepository,
)
from mission_control.adapters.postgres.capability.capability_search_repository import (
    PostgresCatalogSearchRepository,
)
from mission_control.adapters.postgres.capability.external_candidates import (
    PostgresExternalCandidateRepository,
)
from mission_control.adapters.postgres.connections import (
    create_application_postgres_pool,
    create_postgres_pool,
)
from mission_control.adapters.postgres.control_plane.definition_repository import (
    PostgresDefinitionRepository,
)
from mission_control.application.capabilities.capability_search import (
    CapabilitySearchResponse,
    CapabilitySearchService,
)
from mission_control.application.capabilities.external_capability_discovery import (
    ExternalCapabilityDiscoveryService,
    ExternalDiscoveryBatch,
)
from mission_control.application.coordinator.coordinator_facade import (
    BlueprintRuntimeStatus,
    CapabilityDetail,
    CoordinatorBootstrap,
    CoordinatorFeatureFlags,
    CoordinatorLimits,
    InMemoryCoordinatorAuditSink,
    ProductionCoordinatorFacade,
    WorkflowDesignValidation,
)
from mission_control.bootstrap.settings import PROJECT_ROOT, Settings, get_settings
from mission_control.domain.authoring.canonical import sha256_digest
from mission_control.domain.authoring.contracts import (
    AgentProfileDefinition,
    DefinitionKind,
    DefinitionSelector,
    ExactDefinitionRef,
    PublishedDefinition,
    RuntimeProfileDefinition,
    SkillDefinition,
    StageGraphBlueprint,
    WorkflowImplementationBindingDefinition,
    WorkflowTypeDefinition,
    WorkspaceTemplateDefinition,
)
from mission_control.domain.coordinator.contracts import (
    AuthorizationState,
    CapabilitySearchHit,
    CapabilitySearchRequest,
)
from mission_control.domain.coordinator.launch import (
    BlueprintFamily,
)

SEARCH_PLAN: tuple[tuple[str, frozenset[DefinitionKind]], ...] = (
    (
        "public company technology research with cited independent browser verification",
        frozenset({DefinitionKind.WORKFLOW_TYPE}),
    ),
    (
        "read-only public web discovery servers with structured source evidence",
        frozenset({DefinitionKind.MCP_SERVER}),
    ),
    (
        "read-only public web search tools returning source URLs and page evidence",
        frozenset({DefinitionKind.MCP_TOOL}),
    ),
    (
        "reviewed public web research and browser navigation verification procedures",
        frozenset({DefinitionKind.SKILL}),
    ),
    (
        "browser-capable two-source public research agent profile",
        frozenset({DefinitionKind.AGENT_PROFILE}),
    ),
)
EXTERNAL_MCP_DISCOVERY_QUERY = "search"
EXTERNAL_SKILL_DISCOVERY_QUERY = "public web research and browser verification"


@dataclass(frozen=True)
class ProfileDerivedCapabilitySelection:
    workflow_hit: CapabilitySearchHit
    profile_hit: CapabilitySearchHit
    profile_record: PublishedDefinition
    selected_hits: tuple[CapabilitySearchHit, ...]
    requests: tuple[CapabilitySearchRequest, ...]


@dataclass(frozen=True)
class MCPPlanningProof:
    bootstrap: CoordinatorBootstrap
    progressive_skill: dict[str, object]
    selection: ProfileDerivedCapabilitySelection
    workflow_detail: CapabilityDetail
    workflow_contract: dict[str, object]
    external_discovery: dict[str, object] | None
    candidate_design_validation: WorkflowDesignValidation | None
    transport: dict[str, object]


@dataclass(frozen=True)
class LiveCoordinatorPrincipal:
    actor_id: str
    tenant_scope: str
    roles: frozenset[str]
    permissions: frozenset[str]
    request_scope: str = ""


class LiveRuntimeReadiness:
    def __init__(self, *, stagegraph_task_queue: str) -> None:
        self._stagegraph_task_queue = stagegraph_task_queue

    async def snapshot(self) -> tuple[BlueprintRuntimeStatus, ...]:
        return (
            BlueprintRuntimeStatus(
                family=BlueprintFamily.STAGE_GRAPH,
                executable=True,
                reason="Scenario D coordinator owns a bounded worker on the selected queue",
                evidence_ref=f"temporal-task-queue:{self._stagegraph_task_queue}",
            ),
            BlueprintRuntimeStatus(
                family=BlueprintFamily.GOAL_DIRECTED,
                executable=False,
                reason="Scenario D does not start a GoalDirected worker",
                evidence_ref="scenario-d:goal-directed:not-started",
            ),
        )


class InMemoryMCPCapabilitySearchAdapter:
    def __init__(self, client: Any) -> None:
        self._client = client
        self.token_use: list[dict[str, object]] = []
        self.timings_ms: list[float] = []

    async def search(
        self,
        request: CapabilitySearchRequest,
    ) -> CapabilitySearchResponse:
        payload: dict[str, object] = {
            "query": request.query,
            "kinds": [kind.value for kind in sorted(request.kinds, key=str)],
            "required_capabilities": sorted(request.required_capabilities),
            "limit": request.limit,
        }
        if request.workflow_type_ref is not None:
            payload["workflow_type_ref"] = request.workflow_type_ref.model_dump(mode="json")
        if request.operation_class is not None:
            payload["operation_class"] = request.operation_class
        if request.runtime is not None:
            payload["runtime"] = request.runtime
        started = perf_counter()
        response = await _call_mcp_tool_data(
            self._client,
            "search_capabilities",
            payload,
        )
        self.timings_ms.append(round((perf_counter() - started) * 1_000, 3))
        parsed = CapabilitySearchResponse.model_validate(response)
        self.token_use.extend(
            {
                "request_index": len(self.timings_ms),
                **measurement.model_dump(mode="json"),
            }
            for measurement in parsed.token_use
        )
        return parsed


class CapabilitySearchCaller(Protocol):
    async def search(
        self,
        request: CapabilitySearchRequest,
    ) -> CapabilitySearchResponse: ...


async def run_live_coordinator(
    args: Any,
    *,
    artifact_root: Path,
) -> dict[str, Any]:
    if not args.plan_only:
        raise ValueError(
            "Use --plan-only for discovery. Launches require a checked Mission Control manifest."
        )
    settings = _live_settings()
    catalog_scope = settings.mission_control_catalog_scope
    if not catalog_scope:
        raise ValueError("explicit application catalog scope is required")
    operator_correction_count = 0
    capability_pool = await create_postgres_pool(settings)
    application_pool = await create_application_postgres_pool(settings)
    try:
        definitions = PostgresDefinitionRepository(application_pool, catalog_scope=catalog_scope)
        task_queue = args.task_queue or f"{settings.task_queue_base}-web-research-live"
        audit = InMemoryCoordinatorAuditSink()
        principal = LiveCoordinatorPrincipal(
            actor_id=args.actor_id,
            tenant_scope=args.tenant_scope,
            roles=frozenset({"coordinator_planner"}),
            permissions=frozenset(
                {
                    "catalog.read",
                    "capability.discover",
                    "workflow.design.validate",
                }
            ),
        )
        catalog_index = PostgresCatalogSearchRepository(capability_pool)
        search = CapabilitySearchService(
            search=catalog_index,
            definitions=definitions,
            embeddings=OpenAICapabilityEmbeddingAdapter(settings),
            embedding_model_id=settings.capability_embedding_model,
            embedding_dimensions=settings.capability_embedding_dimensions,
        )
        refs = await definitions.list_published_definition_refs()
        records: tuple[PublishedDefinition, ...] = tuple(
            [await definitions.get(ref) for ref in refs]
        )
        current = _current_records(records)
        coordinator_skill_record = _required_current(
            current,
            DefinitionKind.SKILL,
            "skill.belllabs-workflow-coordinator",
        )
        candidates = PostgresExternalCandidateRepository(
            application_pool, catalog_scope=catalog_scope
        )
        discovery_service = (
            None
            if args.skip_external_discovery
            else _external_discovery_service(settings, candidates)
        )
        prompt_record = current.get(
            (
                DefinitionKind.PROMPT,
                "prompt.coordinator.propose-workflow",
            )
        )
        read_facade = ProductionCoordinatorFacade(
            definitions=definitions,
            catalog_index=catalog_index,
            search=search,
            readiness=LiveRuntimeReadiness(stagegraph_task_queue=task_queue),
            coordinator_skill=DefinitionSelector(exact=coordinator_skill_record.ref),
            prompt_bindings=(
                {"propose_workflow": prompt_record.ref} if prompt_record is not None else {}
            ),
            flags=CoordinatorFeatureFlags(
                capability_search_enabled=True,
                external_discovery_enabled=discovery_service is not None,
                coordinator_launch_enabled=False,
            ),
            audit=audit,
            discovery=discovery_service,
            limits=CoordinatorLimits(request_timeout_seconds=120),
        )
        planning = await _run_mounted_mcp_planning(
            read_facade,
            settings=settings,
            principal=principal,
            current=current,
            tenant_scope=args.tenant_scope,
            candidates=candidates,
            npx_package_version=settings.npx_skills_package_version,
            skip_external_discovery=args.skip_external_discovery,
        )
        bootstrap = planning.bootstrap
        progressive_skill = planning.progressive_skill
        selection = planning.selection
        workflow_hit = selection.workflow_hit
        selected_hits = selection.selected_hits
        requests = selection.requests
        projection_generation_proof = await _projection_generation_proof(
            PostgresProjectionGenerationRepository(capability_pool),
            tenant_scope=args.tenant_scope,
            hits=(workflow_hit, *selected_hits),
        )
        selected_identities = {
            (ref.kind, ref.logical_id) for ref in (_required_hit_ref(hit) for hit in selected_hits)
        }
        if selected_identities != REQUIRED_SELECTED_IDENTITIES:
            raise RuntimeError(
                "profile-derived selection does not satisfy the Scenario D "
                "post-retrieval acceptance contract"
            )
        workflow_ref = _required_hit_ref(workflow_hit)
        workflow_record = _required_current(
            current, DefinitionKind.WORKFLOW_TYPE, workflow_ref.logical_id
        )
        if workflow_record.ref != workflow_ref:
            raise RuntimeError("Workflow Type search evidence is not the current PostgreSQL head")
        workflow_detail = planning.workflow_detail
        workflow_contract = planning.workflow_contract
        implementation = _implementation_for(current, workflow_ref)
        assert isinstance(
            implementation.definition,
            WorkflowImplementationBindingDefinition,
        )
        implementation_definition = implementation.definition
        runtime_record = _required_current(
            current,
            DefinitionKind.RUNTIME_PROFILE,
            implementation_definition.runtime_profile_ref.logical_id,
        )
        workspace_record = _required_current(
            current,
            DefinitionKind.WORKSPACE_TEMPLATE,
            implementation_definition.workspace_template_ref.logical_id,
        )
        assert isinstance(workflow_record.definition, WorkflowTypeDefinition)
        assert isinstance(runtime_record.definition, RuntimeProfileDefinition)
        assert isinstance(workspace_record.definition, WorkspaceTemplateDefinition)
        blueprint_record = _record_for_exact_ref(
            current,
            implementation_definition.blueprint_ref,
        )
        if not isinstance(blueprint_record.definition, StageGraphBlueprint):
            raise RuntimeError("Scenario D selected implementation is not a StageGraph")
        external_discovery = planning.external_discovery
        candidate_design_validation = planning.candidate_design_validation
        return {
            "mode": "live-coordinator-plan-only",
            "mission_digest": sha256_digest(args.goal),
            "coordinator_transport": planning.transport,
            "coordinator_bootstrap": bootstrap.model_dump(mode="json"),
            "progressive_coordinator_skill": progressive_skill,
            "workflow_type_search_ref": workflow_ref.model_dump(mode="json"),
            "workflow_type_exact_contract": {
                "detail": workflow_detail.model_dump(mode="json"),
                "resource": workflow_contract,
            },
            "internal_search_requests": [request.model_dump(mode="json") for request in requests],
            "selected_capability_hits": [hit.model_dump(mode="json") for hit in selected_hits],
            "selection_basis": {
                "strategy": "top-current-profile-derived-exact-dependencies",
                "agent_profile_ref": selection.profile_record.ref.model_dump(mode="json"),
                "required_identity_assertion_phase": "post-retrieval-only",
                "external_candidates_authorize_selection": False,
                "query_identity_hints_absent": _selection_queries_are_name_free(requests),
                "current_head_and_digest_verified": True,
            },
            "projection_generation": projection_generation_proof,
            "external_discovery": external_discovery,
            "candidate_design_validation": (
                candidate_design_validation.model_dump(mode="json")
                if candidate_design_validation is not None
                else None
            ),
            "measured_metrics": {
                "operator_correction_count": operator_correction_count,
                "planning_elapsed_ms": planning.transport["planning_elapsed_ms"],
                "search_estimated_tokens_total": planning.transport[
                    "search_estimated_tokens_total"
                ],
                "audit_event_count": len(audit.events),
            },
            "coordinator_audit": {
                "event_count": len(audit.events),
                "events": [event.model_dump(mode="json") for event in audit.events],
            },
        }

    finally:
        await application_pool.close()
        await capability_pool.close()


def _live_settings() -> Settings:
    """Bind reviewed workspace Node/npx artifacts without relying on host PATH."""

    node = (Path(sys.base_prefix).resolve().parent / "node" / "bin" / "node.exe").resolve(
        strict=True
    )
    npx = (get_settings().workspace_root / ".tools" / "node_modules" / ".bin" / "npx.CMD").resolve(
        strict=True
    )
    node_path = str(node.parent)
    current_path = os.environ.get("PATH", "")
    if node_path.casefold() not in {
        part.casefold() for part in current_path.split(os.pathsep) if part
    }:
        os.environ["PATH"] = node_path + os.pathsep + current_path
    return Settings().model_copy(
        update={
            "npx_skills_executable": str(npx),
            "web_research_agent_browser_node": node,
            # The preview Registry routinely responds just beyond the ten-second
            # application default. Keep the live proof bounded, but align it with
            # the already-proven Scenario B discovery envelope.
            "external_discovery_request_timeout_seconds": 30.0,
            "external_discovery_command_timeout_seconds": 60.0,
            "external_discovery_max_retries": 4,
            "web_research_browser_command_timeout_seconds": 60.0,
            "web_research_browser_timeout_seconds": 240.0,
        }
    )


def _external_discovery_service(
    settings: Settings,
    candidates: PostgresExternalCandidateRepository,
) -> ExternalCapabilityDiscoveryService:
    return ExternalCapabilityDiscoveryService(
        enabled=True,
        mcp_registry=MCPRegistryAdapter(
            HttpxMCPRegistryRunner(),
            base_url=settings.mcp_registry_base_url,
            api_version=settings.mcp_registry_api_version,
            timeout_seconds=settings.external_discovery_request_timeout_seconds,
            max_response_bytes=settings.external_discovery_max_output_bytes,
            max_pages=settings.external_discovery_max_pages,
            max_retries=settings.external_discovery_max_retries,
        ),
        skills=NpxSkillsDiscoveryAdapter(
            AsyncioSkillDiscoverySubprocessRunner(),
            executable=settings.npx_skills_executable,
            package_version=settings.npx_skills_package_version,
            timeout_seconds=settings.external_discovery_command_timeout_seconds,
            max_output_bytes=settings.external_discovery_max_output_bytes,
        ),
        candidates=candidates,
        max_results=settings.external_discovery_max_results,
    )


async def _run_mounted_mcp_planning(
    facade: ProductionCoordinatorFacade,
    *,
    settings: Settings,
    principal: LiveCoordinatorPrincipal,
    current: dict[tuple[DefinitionKind, str], PublishedDefinition],
    tenant_scope: str,
    candidates: PostgresExternalCandidateRepository,
    npx_package_version: str,
    skip_external_discovery: bool,
) -> MCPPlanningProof:
    """Exercise the real agent-facing FastMCP schemas before any launch mutation."""

    from mission_control.interfaces.mcp.coordinator_http_client import mounted_coordinator_client
    from mission_control.interfaces.mcp.coordinator_server import CoordinatorPrincipal

    planning_started = perf_counter()
    async with mounted_coordinator_client(
        settings=settings,
        facade=cast(Any, facade),
        principal=CoordinatorPrincipal(
            actor_id=principal.actor_id,
            tenant_scope=principal.tenant_scope,
            request_scope=principal.request_scope or principal.tenant_scope,
            roles=principal.roles,
            permissions=principal.permissions,
        ),
    ) as client:
        tools = await client.list_tools()
        tool_snapshot = {
            "schema_version": "fastmcp-tools-list/1",
            "tools": [
                tool.model_dump(mode="json", exclude_none=True)
                for tool in sorted(tools, key=lambda item: item.name)
            ],
        }
        bootstrap = CoordinatorBootstrap.model_validate(
            await _call_mcp_tool_data(client, "coordinator_bootstrap", {})
        )
        progressive_skill = await _progressive_coordinator_skill_proof(
            client,
            bootstrap=bootstrap,
            current=current,
        )
        search_adapter = InMemoryMCPCapabilitySearchAdapter(client)
        selection = await _retrieve_exact_capabilities(
            search_adapter,
            tenant_scope=tenant_scope,
            current=current,
        )
        workflow_ref = _required_hit_ref(selection.workflow_hit)
        workflow_detail = CapabilityDetail.model_validate(
            await _call_mcp_tool_data(
                client,
                "get_capability",
                {"exact_ref": workflow_ref.model_dump(mode="json")},
            )
        )
        workflow_contract = await _mcp_read_json_resource(
            client,
            (
                "belllabs://workflow-types/"
                f"{workflow_ref.logical_id}/{workflow_ref.revision}/contract"
            ),
        )
        external_discovery = (
            None
            if skip_external_discovery
            else await _external_discovery_proof(
                client,
                candidates=candidates,
                npx_package_version=npx_package_version,
            )
        )
        candidate_design_validation: WorkflowDesignValidation | None = None
        if external_discovery is not None:
            workflow_record = _record_for_exact_ref(current, workflow_ref)
            if not isinstance(workflow_record.definition, WorkflowTypeDefinition):
                raise RuntimeError("selected workflow exact contract has the wrong kind")
            implementation = _implementation_for(current, workflow_ref)
            assert isinstance(
                implementation.definition,
                WorkflowImplementationBindingDefinition,
            )
            blueprint_record = _record_for_exact_ref(
                current,
                implementation.definition.blueprint_ref,
            )
            if not isinstance(blueprint_record.definition, StageGraphBlueprint):
                raise RuntimeError("candidate validation fixture is not a StageGraph")
            candidate_id = _first_discovered_candidate_id(external_discovery)
            candidate_design_validation = WorkflowDesignValidation.model_validate(
                await _call_mcp_tool_data(
                    client,
                    "validate_workflow_design",
                    {
                        "draft": _candidate_only_design_draft(
                            workflow=workflow_record.definition,
                            blueprint=blueprint_record.definition,
                            candidate_id=candidate_id,
                        )
                    },
                )
            )
            if (
                candidate_design_validation.launchable
                or not candidate_design_validation.requires_publication
                or candidate_id not in candidate_design_validation.candidate_ids_requiring_promotion
            ):
                raise RuntimeError("external candidate design validation granted launch authority")
    planning_calls = [
        "coordinator_bootstrap",
        "get_capability:coordinator-skill-metadata",
        "read_resource:coordinator-skill-manifest",
        *["search_capabilities" for _request in selection.requests],
        "get_capability:workflow-type-exact",
        "read_resource:workflow-type-contract",
    ]
    if external_discovery is not None:
        planning_calls.extend(
            [
                "discover_mcp_servers",
                "discover_agent_skills",
                "validate_workflow_design:candidate-only",
            ]
        )
    return MCPPlanningProof(
        bootstrap=bootstrap,
        progressive_skill=progressive_skill,
        selection=selection,
        workflow_detail=workflow_detail,
        workflow_contract=workflow_contract,
        external_discovery=external_discovery,
        candidate_design_validation=candidate_design_validation,
        transport={
            "kind": "mounted-fastapi-streamable-http",
            "server": "BellLabs Coordinator",
            "schema_version": "1",
            "tool_schema_count": len(tools),
            "tool_schema_digest": sha256_digest(tool_snapshot),
            "tool_names": [tool.name for tool in sorted(tools, key=lambda item: item.name)],
            "planning_calls": planning_calls,
            "planning_elapsed_ms": round(
                (perf_counter() - planning_started) * 1_000,
                3,
            ),
            "search_call_timings_ms": search_adapter.timings_ms,
            "search_token_use": search_adapter.token_use,
            "search_estimated_tokens_total": sum(
                cast(int, item["estimated_tokens"]) for item in search_adapter.token_use
            ),
            "mutation_calls": [],
            "stable_envelope": True,
        },
    )


async def _progressive_coordinator_skill_proof(
    client: Any,
    *,
    bootstrap: CoordinatorBootstrap,
    current: dict[tuple[DefinitionKind, str], PublishedDefinition],
) -> dict[str, object]:
    selected_ref = bootstrap.coordinator_skill_ref
    record = _record_for_exact_ref(current, selected_ref)
    if not isinstance(record.definition, SkillDefinition):
        raise RuntimeError("bootstrap coordinator skill ref has the wrong catalog kind")
    metadata = CapabilityDetail.model_validate(
        await _call_mcp_tool_data(
            client,
            "get_capability",
            {"exact_ref": selected_ref.model_dump(mode="json")},
        )
    )
    manifest = await _mcp_read_json_resource(
        client,
        (f"belllabs://catalog/skill/{selected_ref.logical_id}/{selected_ref.revision}/manifest"),
    )
    skill_entry = next(
        (entry for entry in record.definition.file_manifest if entry.path == "SKILL.md"),
        None,
    )
    if skill_entry is None:
        raise RuntimeError("selected coordinator skill manifest has no SKILL.md")
    skill_path = (
        PROJECT_ROOT / ".agents" / "skills" / record.definition.skill_name / "SKILL.md"
    ).resolve(strict=True)
    skill_bytes = await asyncio.to_thread(skill_path.read_bytes)
    actual_digest = f"sha256:{sha256(skill_bytes).hexdigest()}"
    if actual_digest != skill_entry.digest or len(skill_bytes) != skill_entry.size_bytes:
        raise RuntimeError("exact coordinator SKILL.md differs from its PostgreSQL manifest")
    return {
        "bootstrap_selected_ref": selected_ref.model_dump(mode="json"),
        "metadata_read_before_file": metadata.model_dump(mode="json"),
        "manifest_resource": manifest,
        "exact_skill_file": {
            "path": str(skill_path),
            "digest": actual_digest,
            "size_bytes": len(skill_bytes),
            "loaded_after_bootstrap_selection": True,
            "content_omitted_from_result": True,
        },
    }


async def _external_discovery_proof(
    client: Any,
    *,
    candidates: PostgresExternalCandidateRepository,
    npx_package_version: str,
) -> dict[str, object]:
    """Query both discovery tools through FastMCP and prove PostgreSQL persistence."""

    mcp, skills = await asyncio.gather(
        _call_mcp_tool_data(
            client,
            "discover_mcp_servers",
            {"query": EXTERNAL_MCP_DISCOVERY_QUERY},
        ),
        _call_mcp_tool_data(
            client,
            "discover_agent_skills",
            {"query": EXTERNAL_SKILL_DISCOVERY_QUERY},
        ),
    )
    mcp_batch = ExternalDiscoveryBatch.model_validate(mcp)
    skills_batch = ExternalDiscoveryBatch.model_validate(skills)
    persisted: list[dict[str, object]] = []
    for candidate in (*mcp_batch.candidates, *skills_batch.candidates):
        record = await candidates.get_candidate(candidate.candidate_id)
        if record.candidate != candidate:
            raise RuntimeError("external candidate readback does not match this discovery batch")
        evidence = await candidates.get_evidence(record.evidence_id)
        if evidence.evidence.raw_response_digest != candidate.raw_response_digest:
            raise RuntimeError("external discovery evidence digest does not match candidate")
        persisted.append(
            {
                "candidate_id": candidate.candidate_id,
                "candidate_record_id": record.candidate_record_id,
                "candidate_content_digest": record.content_digest,
                "candidate_recorded_at": record.recorded_at.isoformat(),
                "evidence_id": evidence.evidence_id,
                "evidence_record_digest": evidence.record_digest,
                "evidence_recorded_at": evidence.recorded_at.isoformat(),
                "source": candidate.source.value,
                "source_version": evidence.evidence.source_version,
                "query": candidate.query,
                "retrieved_at": evidence.evidence.retrieved_at.isoformat(),
                "raw_response_digest": candidate.raw_response_digest,
                "raw_response_size_bytes": (evidence.evidence.raw_response_size_bytes),
                "trust_tier": candidate.trust_tier,
                "inspection_status": candidate.inspection_status,
                "promoted_ref": candidate.promoted_ref,
            }
        )
    return {
        "mcp_registry": mcp_batch.model_dump(mode="json"),
        "npx_skills": skills_batch.model_dump(mode="json"),
        "npx_package_version": npx_package_version,
        "persisted_candidate_records": persisted,
        "selection_policy": (
            "candidate-only; external discoveries never authorize exact selection"
        ),
    }


async def _call_mcp_tool_data(
    client: Any,
    tool_name: str,
    arguments: dict[str, object],
) -> object:
    result = await client.call_tool(tool_name, arguments, timeout=120)
    envelope = result.data
    if not isinstance(envelope, dict):
        raise RuntimeError(f"coordinator MCP tool returned no stable envelope: {tool_name}")
    if envelope.get("ok") is not True:
        error = envelope.get("error")
        raise RuntimeError(f"coordinator MCP tool failed: {tool_name}: {error}")
    if "data" not in envelope:
        raise RuntimeError(f"coordinator MCP tool returned no data: {tool_name}")
    return envelope["data"]


async def _mcp_read_json_resource(client: Any, uri: str) -> dict[str, object]:
    resources = await client.read_resource(uri)
    if len(resources) != 1 or not isinstance(resources[0].text, str):
        raise RuntimeError("coordinator MCP resource returned the wrong content shape")
    try:
        payload = json.loads(resources[0].text)
    except json.JSONDecodeError as error:
        raise RuntimeError("coordinator MCP resource returned non-JSON content") from error
    if not isinstance(payload, dict):
        raise RuntimeError("coordinator MCP resource returned a non-object contract")
    return payload


def _first_discovered_candidate_id(discovery: dict[str, object]) -> str:
    for key in ("mcp_registry", "npx_skills"):
        batch = discovery.get(key)
        if isinstance(batch, dict):
            values = batch.get("candidates")
            if isinstance(values, list) and values:
                candidate = values[0]
                if isinstance(candidate, dict):
                    candidate_id = candidate.get("candidate_id")
                    if isinstance(candidate_id, str) and candidate_id:
                        return candidate_id
    raise RuntimeError("external discovery returned no candidate for quarantine proof")


def _candidate_only_design_draft(
    *,
    workflow: WorkflowTypeDefinition,
    blueprint: StageGraphBlueprint,
    candidate_id: str,
) -> dict[str, object]:
    return {
        "draft_id": f"candidate-quarantine-proof:{uuid4()}",
        "purpose": workflow.purpose,
        "proposed_workflow_type": workflow.model_dump(mode="json"),
        "blueprint_family": "StageGraph",
        "proposed_stage_graph": blueprint.model_dump(mode="json"),
        "input_contract": workflow.input_admission_contract,
        "invariants": sorted(workflow.invariants),
        "obligations": sorted(workflow.obligations),
        "output_contracts": sorted(workflow.output_contracts),
        "linked_run_slots": [],
        "requested_assets": [
            {
                "candidate_id": candidate_id,
                "purpose": "candidate-only discovery cannot authorize launch",
            }
        ],
        "requested_authority": workflow.authority_ceiling.model_dump(mode="json"),
        "workspace_requirements": workflow.workspace_contract.model_dump(mode="json"),
        "budgets": workflow.authority_ceiling.budgets.model_dump(mode="json"),
        "rationale": (
            "Prove that an external discovery remains quarantined until inspection "
            "and authorized publication."
        ),
    }


def _selection_queries_are_name_free(
    requests: tuple[CapabilitySearchRequest, ...],
) -> bool:
    queries = "\n".join(request.query.casefold() for request in requests)
    forbidden_hints = (
        "firecrawl",
        "tavily",
        "agent-browser",
        "mcp.firecrawl",
        "mcp.tavily",
        "firecrawl_search",
        "tavily_search",
    )
    return not any(hint in queries for hint in forbidden_hints)


async def _projection_generation_proof(
    repository: PostgresProjectionGenerationRepository,
    *,
    tenant_scope: str,
    hits: tuple[CapabilitySearchHit, ...],
) -> dict[str, object]:
    generations = {
        hit.projection_generation for hit in hits if hit.projection_generation is not None
    }
    if len(generations) != 1:
        raise RuntimeError("selected search evidence spans multiple projection generations")
    projection_generation = next(iter(generations))
    record = await repository.get(tenant_scope, projection_generation)
    if (
        record is None
        or record.state != "active"
        or record.actual_count != record.expected_count
        or record.actual_source_set_digest != record.expected_source_set_digest
    ):
        raise RuntimeError("selected search generation lacks active source-set verification")
    active_by_kind: dict[str, str] = {}
    for kind in sorted({hit.kind for hit in hits}, key=lambda item: item.value):
        active = await repository.active_for_kind(tenant_scope, kind)
        if active != projection_generation:
            raise RuntimeError("selected search evidence is not from the active kind generation")
        active_by_kind[kind.value] = active
    return {
        "projection_generation": projection_generation,
        "state": record.state,
        "expected_count": record.expected_count,
        "actual_count": record.actual_count,
        "expected_source_set_digest": record.expected_source_set_digest,
        "actual_source_set_digest": record.actual_source_set_digest,
        "embedding_model_id": record.embedding_model_id,
        "embedding_dimensions": record.embedding_dimensions,
        "search_document_format_version": record.search_document_format_version,
        "verified_at": (record.verified_at.isoformat() if record.verified_at is not None else None),
        "activated_at": (
            record.activated_at.isoformat() if record.activated_at is not None else None
        ),
        "active_generation_by_selected_kind": active_by_kind,
    }


async def _retrieve_exact_capabilities(
    search: CapabilitySearchCaller,
    *,
    tenant_scope: str,
    current: dict[tuple[DefinitionKind, str], PublishedDefinition],
) -> ProfileDerivedCapabilitySelection:
    requests: list[CapabilitySearchRequest] = []
    hits: list[CapabilitySearchHit] = []
    workflow_hit: CapabilitySearchHit | None = None
    workflow_ref: ExactDefinitionRef | None = None
    for query, kinds in SEARCH_PLAN:
        request = CapabilitySearchRequest(
            query=query,
            kinds=kinds,
            tenant_scope=tenant_scope,
            workflow_type_ref=workflow_ref,
            limit=30,
        )
        response = await search.search(request)
        requests.append(request)
        if kinds == frozenset({DefinitionKind.WORKFLOW_TYPE}):
            workflow_hit = _top_current_selectable_hit(
                response.hits,
                current=current,
                kind=DefinitionKind.WORKFLOW_TYPE,
            )
            workflow_ref = _required_hit_ref(workflow_hit)
            continue
        hits.extend(response.hits)
    if workflow_hit is None:
        raise RuntimeError("internal search did not return a current selectable Workflow Type")
    profile_hit = _top_current_selectable_hit(
        tuple(hit for hit in hits if hit.kind == DefinitionKind.AGENT_PROFILE),
        current=current,
        kind=DefinitionKind.AGENT_PROFILE,
    )
    profile_ref = _required_hit_ref(profile_hit)
    profile_record = current[(profile_ref.kind, profile_ref.logical_id)]
    if not isinstance(profile_record.definition, AgentProfileDefinition):
        raise RuntimeError("selected Agent Profile rehydrated to the wrong definition kind")
    selected_hits = _profile_derived_selection(
        profile_hit,
        tuple(hits),
        current=current,
    )
    return ProfileDerivedCapabilitySelection(
        workflow_hit=workflow_hit,
        profile_hit=profile_hit,
        profile_record=profile_record,
        selected_hits=selected_hits,
        requests=tuple(requests),
    )


def _top_current_selectable_hit(
    hits: tuple[CapabilitySearchHit, ...],
    *,
    current: dict[tuple[DefinitionKind, str], PublishedDefinition],
    kind: DefinitionKind,
) -> CapabilitySearchHit:
    for hit in hits:
        ref = hit.exact_ref
        if (
            ref is None
            or hit.candidate_id is not None
            or hit.kind != kind
            or hit.authorization_state != AuthorizationState.SELECTABLE
        ):
            continue
        record = current.get((kind, ref.logical_id))
        if (
            record is not None
            and record.ref == ref
            and sha256_digest(record.definition) == ref.digest
        ):
            return hit
    raise RuntimeError(
        f"internal search did not return a current digest-verified selectable {kind.value}"
    )


def _profile_derived_selection(
    profile_hit: CapabilitySearchHit,
    hits: tuple[CapabilitySearchHit, ...],
    *,
    current: dict[tuple[DefinitionKind, str], PublishedDefinition],
) -> tuple[CapabilitySearchHit, ...]:
    profile_ref = _required_hit_ref(profile_hit)
    profile_record = current.get((profile_ref.kind, profile_ref.logical_id))
    if (
        profile_record is None
        or profile_record.ref != profile_ref
        or sha256_digest(profile_record.definition) != profile_ref.digest
        or not isinstance(profile_record.definition, AgentProfileDefinition)
    ):
        raise RuntimeError("selected Agent Profile is not the current digest-verified head")
    profile = profile_record.definition
    derived_refs = frozenset(
        {
            profile_ref,
            *profile.mcp_server_refs,
            *profile.tool_refs,
            *profile.skill_refs,
        }
    )
    selectable_by_ref = {
        ref: hit
        for hit in hits
        if (
            (ref := hit.exact_ref) is not None
            and hit.candidate_id is None
            and hit.authorization_state == AuthorizationState.SELECTABLE
            and current.get((ref.kind, ref.logical_id)) is not None
            and current[(ref.kind, ref.logical_id)].ref == ref
            and sha256_digest(current[(ref.kind, ref.logical_id)].definition) == ref.digest
        )
    }
    selectable_by_ref[profile_ref] = profile_hit
    missing = derived_refs - selectable_by_ref.keys()
    if missing:
        raise RuntimeError(
            "internal bounded search did not retrieve every exact dependency derived "
            "from the selected Agent Profile: "
            + ", ".join(
                sorted(f"{ref.kind.value}:{ref.logical_id}@{ref.revision}" for ref in missing)
            )
        )
    return tuple(
        selectable_by_ref[ref]
        for ref in sorted(
            derived_refs,
            key=lambda item: (
                item.kind.value,
                item.logical_id,
                item.revision,
                item.digest,
            ),
        )
    )


def _current_records(
    records: tuple[PublishedDefinition, ...],
) -> dict[tuple[DefinitionKind, str], PublishedDefinition]:
    current: dict[tuple[DefinitionKind, str], PublishedDefinition] = {}
    for record in records:
        if record.retired_at is not None:
            continue
        key = (record.ref.kind, record.ref.logical_id)
        prior = current.get(key)
        if prior is None or record.ref.revision > prior.ref.revision:
            current[key] = record
    return current


def _required_current(
    current: dict[tuple[DefinitionKind, str], PublishedDefinition],
    kind: DefinitionKind,
    logical_id: str,
) -> PublishedDefinition:
    record = current.get((kind, logical_id))
    if record is None:
        raise RuntimeError(f"published catalog head is unavailable: {kind.value}:{logical_id}")
    return record


def _implementation_for(
    current: dict[tuple[DefinitionKind, str], PublishedDefinition],
    workflow_ref: ExactDefinitionRef,
) -> PublishedDefinition:
    matches = [
        record
        for (kind, _logical_id), record in current.items()
        if kind == DefinitionKind.WORKFLOW_IMPLEMENTATION
        and isinstance(record.definition, WorkflowImplementationBindingDefinition)
        and record.definition.workflow_type_ref == workflow_ref
    ]
    if len(matches) != 1:
        raise RuntimeError("Scenario D requires exactly one current implementation binding")
    return matches[0]


def _record_for_exact_ref(
    records: dict[tuple[DefinitionKind, str], PublishedDefinition],
    ref: ExactDefinitionRef,
) -> PublishedDefinition:
    record = records.get((ref.kind, ref.logical_id))
    if record is None or record.ref != ref or sha256_digest(record.definition) != ref.digest:
        raise RuntimeError(
            "profile-derived exact catalog dependency is not the current "
            f"digest-verified head: {ref.kind.value}:{ref.logical_id}@{ref.revision}"
        )
    return record


def _required_hit_ref(hit: CapabilitySearchHit) -> ExactDefinitionRef:
    if hit.exact_ref is None:
        raise RuntimeError("external candidates cannot authorize a live coordinator run")
    return hit.exact_ref
