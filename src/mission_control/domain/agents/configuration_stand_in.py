"""Read the canonical agent configuration sealed by launch for one stage."""

import json
from typing import cast

from mission_control.domain.engine.canonical_json import decode_value
from mission_control.domain.launch.launch_types import StageStandIn

StandInConfiguration = StageStandIn


def parse_stand_in(body: bytes) -> StandInConfiguration:
    return cast(StandInConfiguration, decode_value(StandInConfiguration, json.loads(body)))
