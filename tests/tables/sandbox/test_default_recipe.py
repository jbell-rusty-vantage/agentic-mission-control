"""FV-D263: the installation's default recipe is the seed's `harness_profile:sandbox-default@1`
recipe, one source: a stage with no recipe is sealed with exactly that recipe's hash."""

from pathlib import Path

import yaml

from mission_control.domain.sandbox.sandbox_configuration import stage_sandbox
from mission_control.domain.sandbox.sandbox_provider_table import named_recipes
from mission_control.domain.sandbox.sandbox_rules import Recipe, recipe_hash

SEED = Path(__file__).resolve().parents[3] / (
    "deployments/component-seed/items/harness_profile/sandbox-default@1.yaml"
)


def test_the_default_recipe_is_the_seeds() -> None:
    recipe = yaml.safe_load(SEED.read_bytes())["body"]["settings"]["recipe"]
    seed = Recipe(recipe["image"], tuple(recipe["setup"]))
    assert named_recipes()["default"] == seed
    sealed = stage_sandbox({})
    assert (sealed.recipe, sealed.recipe_hash, sealed.default_recipe) == (
        seed,
        recipe_hash(seed),
        True,
    )
    assert (sealed.network, sealed.size, sealed.provider) == ("locked", "small", "docker")
