"""A cold Docker recipe belongs to one builder even when several workers see the miss."""

import asyncio
import os
from uuid import uuid4

import pytest

from mission_control.adapters.sandbox.docker_cli import DockerCli
from mission_control.adapters.sandbox.docker_sandbox import DockerSandbox, prepared_tag
from mission_control.domain.sandbox.sandbox_rules import Recipe, recipe_hash
from mission_control.domain.surface.edge_types import TenantId


@pytest.mark.skipif(os.getenv("MC_TEST_COLD_BUILD") != "1", reason="requires Docker Engine")
def test_four_workers_share_one_cold_build():
    """Run independent provider instances against the same daemon, then verify the build ID."""
    from tests.conformance.sandbox.docker_cells import BASE

    async def exercise():
        cli = DockerCli(os.environ)
        tenant = TenantId(uuid4())
        recipe = Recipe(BASE.image, ("sleep 2",))
        digest = recipe_hash(recipe)
        tag = prepared_tag(tenant, digest)
        assert await DockerSandbox(cli).prepared(tenant, digest) is None
        workers = [str(uuid4()) for _ in range(4)]
        try:
            results = await asyncio.gather(
                *(DockerSandbox(cli).prepare(tenant, recipe, digest, worker) for worker in workers),
                return_exceptions=True,
            )
            assert results == [tag] * len(workers)
            inspect = await cli.check(
                ["image", "inspect", "-f", '{{index .Config.Labels "mc.build"}}', tag]
            )
            assert inspect.text in workers
            assert await DockerSandbox(cli).prepare(tenant, recipe, digest, "later") == tag
            assert (
                await cli.check(
                    ["image", "inspect", "-f", '{{index .Config.Labels "mc.build"}}', tag]
                )
            ).text == inspect.text
            name = "mc-prepare-" + tag.removeprefix("mc-prepared:")
            assert (await cli.run(["inspect", "--type", "container", name])).code != 0
        finally:
            await cli.run(["image", "rm", tag])

    asyncio.run(exercise())
