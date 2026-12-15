"""The secrets a sealed configuration uses (10, 7.10): the model's key, each roster subagent's own
model's key (GH-200) and each MCP header's."""

from mission_control.domain.agents.agent_configuration import (
    EffectiveAgentConfig,
    WorkerConfiguration,
)


def secret_names(cfg: WorkerConfiguration) -> tuple[str, ...]:
    names: list[str] = []
    models = [cfg.model]
    if isinstance(cfg, EffectiveAgentConfig):
        models.extend(child.model for child in cfg.roster if child.model is not None)
    for model in models:
        key = model.body.get("key")
        if isinstance(key, str):
            names.append(key)
    for server in cfg.mcp_servers if isinstance(cfg, EffectiveAgentConfig) else ():
        names.extend(server.headers.values())
    return tuple(sorted(set(names)))
