"""Read the selected workflow grant once in each process. API needs only the catalog."""

import json
from pathlib import Path

from mission_control.adapters.knowledge.operations import KnowledgeOperations
from mission_control.application.run.knowledge_stage import KnowledgeCustody, KnowledgeStage
from mission_control.bootstrap.process_settings import ProcessSettings
from mission_control.domain.engine.compiler.knowledge_contracts import KnowledgeCatalog


def knowledge_catalog(settings: ProcessSettings) -> KnowledgeCatalog | None:
    path = settings.values.get("MC_KNOWLEDGE_WORKFLOW_FILE")
    return KnowledgeCatalog.load(json.loads(Path(path).read_bytes())) if path else None


def knowledge_stage(settings: ProcessSettings, custody: KnowledgeCustody) -> KnowledgeStage | None:
    path = settings.values.get("MC_KNOWLEDGE_WORKFLOW_FILE")
    if not path:
        return None
    route = json.loads(Path(path).read_bytes())
    return KnowledgeStage(KnowledgeCatalog.load(route), KnowledgeOperations(route), custody)
