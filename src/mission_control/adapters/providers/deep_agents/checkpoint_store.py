"""Session-scoped async LangGraph saver over schema 1.0.0's provider checkpoints."""

from __future__ import annotations

import base64
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Never, cast
from uuid import UUID, uuid5

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
)
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from mission_control.adapters.postgres.scope import LoginPool, Scope
from mission_control.adapters.postgres.wrappers import functions, reads
from mission_control.adapters.postgres.wrappers.row_types import (
    ProviderCheckpointGetRow,
    ProviderCheckpointListRow,
)
from mission_control.application.ports.blob_custody_port import BlobBytes
from mission_control.application.ports.provider_port import SessionRef
from mission_control.application.ports.session_recorder_port import (
    DriverSuperseded as DriverSuperseded,
)
from mission_control.domain.json_value import JsonValue

MAX_INLINE = 262_144


def config_for(thread: str, namespace: str = "", checkpoint: str | None = None) -> RunnableConfig:
    fields = {"thread_id": thread, "checkpoint_ns": namespace}
    if checkpoint is not None:
        fields["checkpoint_id"] = checkpoint
    return {"configurable": fields}


def session_config(session: SessionRef) -> RunnableConfig:
    thread = str(session.handle["thread_id"])
    if anchor := session.handle.get("fork_anchor"):
        result = config_for(thread)
        result["metadata"] = {
            "mc_fork_anchor": anchor,
            "mc_copied_frontier": session.handle.get("copied_frontier"),
        }
        return result
    if "copied_frontier" in session.handle:
        # The destination contains only the reachable prefix. Opening its head lets
        # LangGraph resume the original enclosing task ID and its saved child. Naming
        # a root checkpoint explicitly would replay the parent with a new child ID.
        config = config_for(thread)
        config["metadata"] = {
            "mc_copied_frontier": session.handle["copied_frontier"],
            "mc_source_session": session.handle["source_session"],
        }
        return config
    namespace = str(session.handle.get("checkpoint_ns", ""))
    origin = cast(str | None, session.handle.get("checkpoint_id"))
    config = config_for(thread, namespace, origin)
    if origin is not None:
        identity = session.handle.get("selection_id", thread)
        config["metadata"] = {"mc_resume_selection": f"{identity}:{thread}:{namespace}:{origin}"}
    return config


def thread_id(run: UUID, address: str, attempt: int, session: int) -> str:
    return str(uuid5(run, f"{address}/attempt:{attempt}/session:{session}"))


async def _guard[T](operation: Awaitable[T]) -> T:
    try:
        return await operation
    except Exception as exc:
        if getattr(exc, "message", str(exc)) == "checkpoint_driver_superseded":
            raise DriverSuperseded from exc
        raise


@dataclass(frozen=True)
class SelectedBranch:
    thread: str
    namespace: str
    marker: str
    prior_head: str | None


class SelectionScope:
    """Resolve live reads against the branch this drive selected, including pending writes."""

    def __init__(
        self,
        latest: Callable[[str, str, str], Awaitable[str | None]],
        adopt: Callable[[str, str, str, str], Awaitable[None]],
    ) -> None:
        self.latest = latest
        self.adopt = adopt
        self.active: ContextVar[SelectedBranch | None] = ContextVar("selected_branch", default=None)

    async def begin(self, thread: str, namespace: str, marker: str, legacy: str | None) -> bool:
        head = await self.latest(thread, namespace, marker)
        if head is None and legacy is not None:
            head = await self.latest(thread, namespace, legacy)
            if head is not None:
                await self.adopt(thread, namespace, head, marker)
        # An unadvanced selection still uses the explicit origin for its first read.
        # Leave the true thread head visible to the SDK when it checks for replay.
        self.active.set(SelectedBranch(thread, namespace, marker, head))
        return head is not None

    async def point(self, cfg: Mapping[str, Any]) -> str | None:
        if (point := cfg.get("checkpoint_id")) is not None:
            return cast(str, point)
        branch = self.active.get()
        if branch and (cfg["thread_id"], cfg.get("checkpoint_ns", "")) == (
            branch.thread,
            branch.namespace,
        ):
            return (
                await self.latest(branch.thread, branch.namespace, branch.marker)
                or branch.prior_head
            )
        return None


class CheckpointStore:
    def __init__(self, pool: LoginPool, custody: BlobBytes) -> None:
        self.pool = pool
        self.custody = custody

    def for_session(
        self, scope: Scope, run_id: UUID, unit_address: str, attempt: int, session: int
    ) -> ProviderSaver:
        return ProviderSaver(self, scope, run_id, unit_address, attempt, session)


class ProviderSaver(BaseCheckpointSaver[int]):
    def __init__(
        self,
        store: CheckpointStore,
        scope: Scope,
        run: UUID,
        address: str,
        attempt: int,
        session: int,
    ) -> None:
        super().__init__(serde=JsonPlusSerializer(allowed_msgpack_modules=None))
        self.store = store
        self.pool = store.pool
        self.scope = scope
        self.unit = run, address, attempt, session
        self.thread = thread_id(*self.unit)
        self._claim: ContextVar[tuple[str, tuple[int, int]]] = ContextVar("provider_session_driver")
        self.selection = SelectionScope(self._selection_head, self._adopt_selection)

    async def claim(self, driver: tuple[int, int], *, thread_id: str | None = None) -> None:
        thread = self.thread if thread_id is None else thread_id
        await _guard(functions.claim_provider_session(self.pool, self.scope, thread, *driver))
        self._claim.set((thread, driver))

    def _driver(self, cfg: Mapping[str, Any]) -> tuple[int, int]:
        thread, driver = self._claim.get()
        if cfg["thread_id"] != thread:
            raise ValueError("checkpoint write outside its claimed thread")
        return driver

    async def _encode(self, value: Any) -> tuple[str, bytes | None, str | None]:
        tag, data = self.serde.dumps_typed(value)
        if len(data) <= MAX_INLINE:
            return tag, data, None
        digest = await self.store.custody.put(self.scope.tenant, data, "application/octet-stream")
        return tag, None, digest

    async def _decode(self, tag: str, data: bytes | None, digest: str | None) -> Any:
        if digest is not None:
            data = await self.store.custody.get(self.scope.tenant, digest)
        if data is None:
            raise ValueError("checkpoint has neither inline bytes nor a blob hash")
        return self.serde.loads_typed((tag, data))

    async def _tuple(
        self, row: ProviderCheckpointGetRow | ProviderCheckpointListRow
    ) -> CheckpointTuple:
        writes = await reads.provider_checkpoint_writes(
            self.pool, self.scope, row.thread_id, row.checkpoint_ns, row.checkpoint_id
        )
        pending = [
            (w.task_id, w.channel, await self._decode(w.value_type, w.value, w.value_hash))
            for w in sorted(writes, key=lambda w: (w.task_path, w.task_id, w.idx))
        ]
        parent = (
            config_for(row.thread_id, row.checkpoint_ns, row.parent_checkpoint_id)
            if row.parent_checkpoint_id
            else None
        )
        return CheckpointTuple(
            config_for(row.thread_id, row.checkpoint_ns, row.checkpoint_id),
            await self._decode(row.body_type, row.body, row.body_hash),
            cast(CheckpointMetadata, row.metadata),
            parent,
            pending,
        )

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        cfg = config["configurable"]
        rows = await reads.provider_checkpoint_get(
            self.pool,
            self.scope,
            cfg["thread_id"],
            cfg.get("checkpoint_ns", ""),
            await self.selection.point(cfg),
        )
        return await self._tuple(rows[0]) if rows else None

    async def _selection_head(self, thread: str, namespace: str, marker: str) -> str | None:
        rows = await reads.provider_checkpoint_list(
            self.pool, self.scope, thread, namespace, None, {"mc_resume_selection": marker}, 1
        )
        # A serialized legacy ref uses its thread ID for the missing selection ID.
        if not rows and marker.startswith(f"{thread}:{thread}:{namespace}:"):
            rows = await reads.provider_checkpoint_list(
                self.pool, self.scope, thread, namespace, None, {"mc_adopted_selection": marker}, 1
            )
        return rows[0].checkpoint_id if rows else None

    async def _adopt_selection(self, thread: str, namespace: str, head: str, marker: str) -> None:
        # Retain the old marker and all package data. A retry returning waiting/ended
        # never calls aput, so a fresh adapter must be able to find this same head.
        (row,) = await reads.provider_checkpoint_get(self.pool, self.scope, thread, namespace, head)
        if not isinstance(row.metadata, dict):
            raise ValueError("Checkpoint metadata must be an object")
        await _guard(
            functions.put_provider_checkpoint(
                self.pool,
                self.scope,
                thread,
                namespace,
                head,
                row.parent_checkpoint_id,
                row.run_id,
                row.unit_address,
                row.attempt,
                row.session,
                row.body,
                row.body_hash,
                row.body_type,
                {**row.metadata, "mc_adopted_selection": marker},
                *self._driver({"thread_id": thread}),
            )
        )

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,  # noqa: A002 -- package API
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        cfg = (config or {}).get("configurable", {})
        cursor = (before or {}).get("configurable", {}).get("checkpoint_id")
        rows = await reads.provider_checkpoint_list(
            self.pool,
            self.scope,
            cfg.get("thread_id", self.thread),
            cfg.get("checkpoint_ns"),
            cursor,
            filter,
            limit,
        )
        for row in rows:
            yield await self._tuple(row)

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        cfg = config["configurable"]
        tag, data, digest = await self._encode(checkpoint)
        metadata_for_store: dict[str, Any] = dict(metadata)
        if selection := config.get("metadata", {}).get("mc_resume_selection"):
            metadata_for_store["mc_resume_selection"] = selection
        await _guard(
            functions.put_provider_checkpoint(
                self.pool,
                self.scope,
                cfg["thread_id"],
                cfg.get("checkpoint_ns", ""),
                checkpoint["id"],
                cfg.get("checkpoint_id"),
                *self.unit,
                data,
                digest,
                tag,
                cast(JsonValue, metadata_for_store),
                *self._driver(cfg),
            )
        )
        return config_for(cfg["thread_id"], cfg.get("checkpoint_ns", ""), checkpoint["id"])

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        cfg = config["configurable"]
        packed: list[JsonValue] = []
        for index, (channel, value) in enumerate(writes):
            tag, data, digest = await self._encode(value)
            item: dict[str, JsonValue] = {
                "idx": WRITES_IDX_MAP.get(channel, index),
                "channel": channel,
                "value_type": tag,
            }
            if data is not None:
                item["value"] = base64.b64encode(data).decode("ascii")
            else:
                item["value_hash"] = digest
            packed.append(item)
        await _guard(
            functions.put_provider_checkpoint_writes(
                self.pool,
                self.scope,
                cfg["thread_id"],
                cfg.get("checkpoint_ns", ""),
                cfg["checkpoint_id"],
                task_id,
                task_path,
                packed,
                *self._driver(cfg),
            )
        )

    def get_tuple(self, *args: Any, **kwargs: Any) -> Never:
        raise NotImplementedError("async only")

    list = put = put_writes = get_tuple
    delete_thread = delete_for_runs = copy_thread = prune = get_tuple
    get_delta_channel_history = get_tuple

    async def adelete_thread(self, *args: Any, **kwargs: Any) -> Never:
        raise NotImplementedError("removal is by retention")

    adelete_for_runs = aprune = adelete_thread
