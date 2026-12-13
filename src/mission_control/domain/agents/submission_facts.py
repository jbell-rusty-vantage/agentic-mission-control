"""The exact public fields written with a submitted output."""

from collections.abc import Mapping, Sequence

from mission_control.domain.agents.agent_configuration import ConfigOutput, HistoricalOutput
from mission_control.domain.engine.canonical_json import Hash, hash_canonical
from mission_control.domain.json_value import JsonValue


def submission_facts(
    contract: ConfigOutput | HistoricalOutput,
    request_hash: Hash,
    stated: Mapping[str, JsonValue],
    facts: Mapping[str, JsonValue],
    checks: Sequence[Mapping[str, JsonValue]],
) -> dict[str, JsonValue]:
    registration = getattr(contract, "candidate_registration", None)
    return {
        "name": contract.name,
        "request_hash": request_hash,
        "facts": dict(facts),
        "contract": {
            "hash": hash_canonical(contract),
            "stated": dict(stated),
            "checks": [dict(check) for check in checks],
            "candidate_registration": dict(registration) if registration is not None else None,
        },
    }
