"""Publish through an installation-bound HTTP target using its durable idempotency key."""

import json
from pathlib import Path
from typing import Any, cast
from uuid import UUID

import httpx

from mission_control.adapters.postgres.scope import LoginPool, Scope, in_transaction
from mission_control.adapters.postgres.wrappers import functions
from mission_control.domain.engine.canonical_json import hash_canonical
from mission_control.domain.engine.operator_contracts import OperatorFailure
from mission_control.domain.engine.unit_wire import UnitStart
from mission_control.domain.surface.edge_types import TenantId


class IdempotentEffects:
    def __init__(self, pool: LoginPool, binding_file: str | None) -> None:
        self.pool = pool
        self.targets = json.loads(Path(binding_file).read_text()) if binding_file else {}

    async def deliver(
        self, start: UnitStart, config: dict[str, Any], inputs: dict[str, Any]
    ) -> dict[str, Any]:
        target = self.targets.get(config["target"])
        if not isinstance(target, str):
            raise OperatorFailure("/effect", "The sealed target has no installed transport")
        unit = start.unit
        digest = hash_canonical(inputs)

        async def intent(
            pool: LoginPool, key: UUID | None, answer: dict[str, Any] | None
        ) -> dict[str, Any]:
            value = await functions.effect_intent(
                pool,
                Scope(TenantId(unit.tenant), unit.application),
                unit.run_id,
                unit.address,
                unit.attempt,
                config["effect"],
                digest,
                start.plan_hash,
                key,
                answer,
            )

            return cast(dict[str, Any], value)

        ready = await intent(self.pool, None, None)
        if ready["state"] == "confirmed":
            return cast(dict[str, Any], ready["confirmation"])
        if ready["state"] not in {"dispatch", "reconcile"}:
            raise OperatorFailure("/effect", ready["state"])
        key = ready["key"]
        dispatch = ready["state"] == "dispatch"
        request = {
            "key": key,
            "run_id": str(unit.run_id),
            "address": unit.address,
            "target": config["effect"],
            "input_hash": digest,
            "inputs": inputs,
        }

        async def handoff(pool: LoginPool) -> dict[str, Any]:
            # The intent is already durable. Retain the active unit, line and run locks
            # across the handoff. A transaction retry after I/O must also probe first.
            nonlocal dispatch
            fence = await intent(pool, UUID(key), None)
            if fence["state"] == "confirmed":
                return cast(dict[str, Any], fence["confirmation"])
            if fence["state"] != "fenced":
                raise OperatorFailure("/effect", fence["state"])
            headers = {"Idempotency-Key": key}
            needs_receipt = config.get("result") == "receipt"
            async with httpx.AsyncClient(
                trust_env=False, follow_redirects=False, timeout=20
            ) as client:
                answer = None
                reason = "previous_handoff"
                via = "dispatch"
                if dispatch:
                    dispatch = False
                    answer, reason = await _observation(
                        client, "POST", target, headers, digest, needs_receipt, json=request
                    )
                if answer is None and config.get("status_probe"):
                    via = "probe"
                    answer, reason = await _observation(
                        client, "GET", target, headers, digest, needs_receipt, params={"key": key}
                    )
            if answer is None:
                return {
                    "state": "uncertain",
                    "key": key,
                    "input_hash": digest,
                    "target": config["target"],
                    "effect": config["effect"],
                    "last_operation": via,
                    "reason": reason,
                }
            confirmed = await intent(pool, UUID(key), {**answer, "observed_via": via})
            if confirmed["state"] != "confirmed":
                raise OperatorFailure("/effect", "The supplier did not confirm the prepared input")
            return cast(dict[str, Any], confirmed["confirmation"])

        return await in_transaction(self.pool, handoff)


async def _observation(
    client: httpx.AsyncClient,
    method: str,
    target: str,
    headers: dict[str, str],
    digest: str,
    needs_receipt: bool,
    **options: Any,
) -> tuple[dict[str, Any] | None, str]:
    try:
        response = await client.request(method, target, headers=headers, **options)
        response.raise_for_status()
        answer = response.json()
    except httpx.HTTPStatusError as exc:
        return None, f"http_{exc.response.status_code}"
    except (httpx.RequestError, ValueError) as exc:
        return None, type(exc).__name__
    if not isinstance(answer, dict) or (
        answer.get("key") != headers["Idempotency-Key"]
        or answer.get("input_hash") != digest
        or answer.get("state") != "confirmed"
    ):
        return None, "unconfirmed_observation"
    if needs_receipt and not all(
        isinstance(answer.get(k), str) and answer[k].strip()
        for k in ("operation_id", "destination")
    ):
        return None, "missing_operation_or_destination"
    return answer, "confirmed"
