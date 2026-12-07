"""Small canonical catalog configurations for provider conformance exercises."""

from mission_control.domain.agents.agent_configuration import (
    CONFIG_VERSION,
    ConfigItem,
    EffectiveAgentConfig,
    InstructionSection,
)
from mission_control.domain.engine.canonical_json import hash_bytes, hash_canonical


def catalog_item(ref, body):
    if ref.startswith("schema:"):
        body = {"document": body}
    return ConfigItem(ref, hash_canonical(body), body)


def worker_config(provider, model, instruction, outputs):
    section = InstructionSection(
        "stage", None, hash_bytes(instruction.encode()), instruction, "stage"
    )
    return EffectiveAgentConfig(
        CONFIG_VERSION,
        provider,
        model,
        "worker",
        (section,),
        (),
        (),
        (),
        (),
        tuple(outputs),
        (),
        {"provider": "stage", "model": "stage"},
        {},
    )
