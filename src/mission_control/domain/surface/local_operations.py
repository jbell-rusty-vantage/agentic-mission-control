"""The operations `missionctl` runs on its own machine, with no server (01, 7.6; R-01-49).

One line for each operation whose entry has a local handler, written by the specification that owns
the operation; A1 (step 13) holds each line to its entry. This file
imports nothing outside the domain layer, so that `missionctl` builds no verifier and no handler
of the API.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from mission_control.domain.engine.compiler.authoring_requests import (
    ValidateRequest,
    validate_manifest,
)
from mission_control.domain.surface.edge_types import LocalOperation

LOCAL_OPERATIONS: Mapping[str, LocalOperation] = MappingProxyType(
    {
        "validate": LocalOperation("validate", ValidateRequest, "manifest", validate_manifest),
    }
)
