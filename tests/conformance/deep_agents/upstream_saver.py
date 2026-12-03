"""Run the upstream asynchronous saver suite on the scoped provider store."""

from unittest.mock import patch

from langgraph.checkpoint.conformance import checkpointer_test, validate

from mission_control.adapters.providers.deep_agents.checkpoint_store import CheckpointStore


async def verify_upstream_saver(fixture, session):
    unit = fixture.unit
    store = CheckpointStore(fixture.pool, fixture.custody)

    @checkpointer_test(
        "Mission Control", skip_capabilities={"delete_thread", "delete_for_runs", "prune"}
    )
    async def registered():
        saver = store.for_session(fixture.scope, unit.run_id, unit.address, unit.attempt, session)
        put, write = saver.aput, saver.aput_writes

        async def put_for_driver(config, *args, **kwargs):
            # Upstream generates independent thread IDs. The real drive supplies this claim.
            await saver.claim((1, 1), thread_id=config["configurable"]["thread_id"])
            return await put(config, *args, **kwargs)

        async def write_for_driver(config, *args, **kwargs):
            await saver.claim((1, 1), thread_id=config["configurable"]["thread_id"])
            return await write(config, *args, **kwargs)

        with (
            patch.object(saver, "aput", put_for_driver),
            patch.object(saver, "aput_writes", write_for_driver),
        ):
            yield saver

    report = await validate(registered)
    assert report.passed_all(), report.to_dict()
    for method in ("put", "put_writes", "get_tuple", "list"):
        result = report.results[method]
        assert result.detected and result.passed and result.tests_passed > 0, report.to_dict()
    return report.to_dict()
