"""06 section 18.4, provider saver cases on the installation's actual scoped wrappers."""

from uuid import uuid4, uuid5

import asyncpg
import pytest
from langgraph.checkpoint.base import empty_checkpoint
from langgraph.graph import END, START, StateGraph
from tests.acceptance.test_01_architecture import read_env
from typing_extensions import TypedDict

from mission_control.adapters.postgres.scope import AsyncpgLoginPool, Scope
from mission_control.adapters.postgres.wrappers import functions, reads
from mission_control.adapters.providers.deep_agents.checkpoint_store import (
    DriverSuperseded,
    config_for,
)
from mission_control.application.ports.provider_port import SessionRef
from mission_control.domain.engine.canonical_json import hash_bytes


def saver_for(fixture, session, scope=None):
    unit = fixture.unit
    scope = scope or Scope(fixture.scope.tenant, fixture.scope.application)
    return fixture.adapter.store.for_session(
        scope, unit.run_id, unit.address, unit.attempt, session
    )


def point(n):
    checkpoint = empty_checkpoint()
    checkpoint["id"] = f"checkpoint-{n:04}"
    return checkpoint


async def roundtrip(saver):
    await saver.claim((1, 1))
    config = config_for(saver.thread)
    one, two, three = (point(n) for n in (1, 2, 3))
    parent = await saver.aput(config, one, {"step": 1, "source": "loop"}, {})
    child = await saver.aput(parent, two, {"step": 2, "source": "update"}, {})
    last = await saver.aput(child, three, {"step": 3, "source": "loop"}, {})
    await saver.aput_writes(child, [("ordinary", "b"), ("more", "c")], "b", "z")
    await saver.aput_writes(child, [("ordinary", "a")], "c", "a")
    read = await saver.aget_tuple(child)
    assert read.checkpoint == two and read.metadata == {"step": 2, "source": "update"}
    assert read.parent_config == parent
    assert read.pending_writes == [
        ("c", "ordinary", "a"),
        ("b", "ordinary", "b"),
        ("b", "more", "c"),
    ]
    assert [r.config async for r in saver.alist(config)] == [last, child, parent]
    assert [r.config async for r in saver.alist(config, before=last, limit=1)] == [child]
    assert [r.config async for r in saver.alist(config, filter={"source": "loop"})] == [
        last,
        parent,
    ]
    changed = dict(three, channel_values={"sum": 9})
    await saver.aput(child, changed, {"step": 4, "source": "update"}, {})
    replacement = await saver.aget_tuple(last)
    assert replacement.checkpoint == changed and replacement.metadata["step"] == 4
    return parent, child, last


async def resume_library(fixture, session):
    class State(TypedDict):
        value: int

    saver = saver_for(fixture, session)
    thread = uuid4().hex + uuid4().hex
    await saver.claim((1, 1), thread_id=thread)
    graph = StateGraph(State)
    graph.add_node("first", lambda s: {"value": s["value"] + 1})
    graph.add_node("second", lambda s: {"value": s["value"] + 2})
    graph.add_edge(START, "first")
    graph.add_edge("first", "second")
    graph.add_edge("second", END)
    app = graph.compile(checkpointer=saver, interrupt_before=["second"])
    cfg = config_for(thread)
    assert (await app.ainvoke({"value": 0}, cfg))["value"] == 1
    assert (await app.aget_state(cfg)).next == ("second",)
    assert (await app.ainvoke(None, cfg))["value"] == 3
    assert not (await app.aget_state(cfg)).next


async def write_conflicts(saver, config):
    special = ["__error__", "__scheduled__", "__interrupt__", "__resume__"]
    for version in (1, 2):
        await saver.aput_writes(config, [(name, version) for name in special], "special")
        await saver.aput_writes(config, [("normal", version)], "normal")
    result = await saver.aget_tuple(config)
    assert {c: v for task, c, v in result.pending_writes if task == "special"} == dict.fromkeys(
        special, 2
    )
    assert [(c, v) for task, c, v in result.pending_writes if task == "normal"] == [("normal", 1)]


async def size_cases(fixture, saver):
    cfg = config_for(saver.thread)
    for size in (262144, 262145):
        checkpoint = point(size)
        checkpoint["channel_values"] = {"payload": b"x" * size}
        overhead = len(saver.serde.dumps_typed(checkpoint)[1]) - size
        checkpoint["channel_values"]["payload"] = b"x" * (size - overhead)
        tag, encoded = saver.serde.dumps_typed(checkpoint)
        assert len(encoded) == size
        saved = await saver.aput(cfg, checkpoint, {}, {})
        await saver.aput_writes(saved, [("body", b"x" * size)], "size")
        (row,) = await reads.provider_checkpoint_get(
            fixture.pool, saver.scope, saver.thread, "", checkpoint["id"]
        )
        (write,) = await reads.provider_checkpoint_writes(
            fixture.pool, saver.scope, saver.thread, "", checkpoint["id"]
        )
        if size == 262144:
            assert row.body == encoded and row.body_hash is None
            assert write.value == b"x" * size and write.value_hash is None
        else:
            assert row.body is None and row.body_hash == hash_bytes(encoded)
            assert write.value is None and write.value_hash == hash_bytes(b"x" * size)
            for digest in (row.body_hash, write.value_hash):
                (blob,) = await reads.blob_state(fixture.pool, saver.scope, digest)
                assert (blob.media_type, blob.size) == ("application/octet-stream", size)
        stored = await saver.aget_tuple(saved)
        assert stored.checkpoint == checkpoint and stored.pending_writes == [
            ("size", "body", b"x" * size)
        ]
    with pytest.raises(asyncpg.PostgresError) as error:
        await functions.put_provider_checkpoint(
            fixture.pool,
            saver.scope,
            saver.thread,
            "",
            "absent",
            None,
            *saver.unit,
            None,
            hash_bytes(uuid4().bytes),
            tag,
            {},
            1,
            1,
        )
    assert error.value.message == "checkpoint_blob_missing"


async def copy_cases(fixture, saver, session, source_configs):
    source = [await saver.aget_tuple(config) for config in source_configs]
    unit = fixture.unit
    dest = saver_for(fixture, session)
    last_id = source[-1].checkpoint["id"]
    args = (
        fixture.pool,
        saver.scope,
        saver.thread,
        dest.thread,
        last_id,
        unit.address,
        unit.attempt,
        session,
    )
    assert await functions.copy_provider_thread(*args) == len(source)
    assert await functions.copy_provider_thread(*args) == 0
    other = saver_for(fixture, session + 1)
    await fixture.adapter.copy_session(
        SessionRef(unit, saver.unit[-1], {"thread_id": saver.thread}),
        SessionRef(unit, session + 1, {"thread_id": other.thread}),
    )
    for src in source:
        for target in (dest, other):
            read = await target.aget_tuple(
                config_for(target.thread, checkpoint=src.checkpoint["id"])
            )
            assert read.checkpoint == src.checkpoint and read.metadata == src.metadata
            assert read.pending_writes == src.pending_writes
            if src.parent_config:
                assert read.parent_config == config_for(
                    target.thread, checkpoint=src.parent_config["configurable"]["checkpoint_id"]
                )
            else:
                assert read.parent_config is None
        assert await saver.aget_tuple(src.config) == src


async def driver_cases(fixture, old):
    new = saver_for(fixture, old.unit[-1])
    claim_args = (fixture.pool, old.scope, old.thread, 1, 2)
    assert await functions.claim_provider_session(*claim_args) is True
    assert await functions.claim_provider_session(*claim_args) is False
    await new.claim((1, 2))
    with pytest.raises(DriverSuperseded):
        await old.claim((1, 1))
    with pytest.raises(DriverSuperseded) as lost:
        await old.aput(config_for(old.thread), point(15), {}, {})
    assert lost.value.__cause__.message == "checkpoint_driver_superseded"
    with pytest.raises(DriverSuperseded):
        await old.aput_writes(
            config_for(old.thread, checkpoint=point(1)["id"]), [("stale", 9)], "old"
        )
    assert await new.aget_tuple(config_for(new.thread, checkpoint=point(15)["id"])) is None


def sync_refusals(saver):
    with pytest.raises(NotImplementedError, match="async only"):
        saver.get_delta_channel_history(config=config_for(saver.thread), channels=[])
    for fn, args in (
        ("get", ({},)),
        ("get_tuple", ({},)),
        ("list", ({},)),
        ("put", ({}, {}, {}, {})),
        ("put_writes", ({}, [], "task")),
        ("delete_thread", ("thread",)),
        ("delete_for_runs", (["run"],)),
        ("copy_thread", ("a", "b")),
        ("prune", (["a"],)),
    ):
        with pytest.raises(NotImplementedError, match="async only"):
            getattr(saver, fn)(*args)


async def tenant_case(fixture, saver, config):
    env = read_env()
    peer_id = uuid5(fixture.scope.tenant, "06-checkpoint-peer")
    installer = AsyncpgLoginPool(
        "mc_installation", env["MC_DATABASE_URL_ADMIN"], role="mc_installation"
    )
    try:
        peer = await functions.create_tenant(
            installer, peer_id, fixture.scope.application, "walk-06-checkpoint-peer"
        )
    finally:
        await installer.close()
    other = saver_for(fixture, saver.unit[-1], Scope(peer, fixture.scope.application))
    assert await saver.aget_tuple(config) is not None
    assert await other.aget_tuple(config) is None
    assert [row async for row in other.alist(config)] == []


async def checkpoint_groups(fixture):
    """Exercise independent sessions in one real run, returning the seven completed group names."""
    base = 100000 + uuid4().int % 1000000000
    saver = saver_for(fixture, base)
    configs = await roundtrip(saver)
    await resume_library(fixture, base + 1)
    await write_conflicts(saver, configs[0])
    await copy_cases(fixture, saver, base + 2, configs)
    sizes = saver_for(fixture, base + 4)
    await sizes.claim((1, 1))
    await size_cases(fixture, sizes)
    await tenant_case(fixture, saver, configs[0])
    await driver_cases(fixture, saver)
    sync_refusals(saver)
    for method, args in (
        ("adelete_thread", ("thread",)),
        ("adelete_for_runs", (["run"],)),
        ("aprune", (["thread"],)),
    ):
        with pytest.raises(NotImplementedError, match="removal is by retention"):
            await getattr(saver, method)(*args)
    return ["roundtrip", "writes", "size", "copy", "driver", "refuse", "tenant"]
