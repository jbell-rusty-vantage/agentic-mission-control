"""Which environment variable holds each vendor's key for the work process.

`MC_OPENAI_KEY_VARIABLE` and `MC_ANTHROPIC_KEY_VARIABLE` name the variable, never its value, so an
installation can bill a vendor project of its choice (for example `SECOND_OPENAI_API_KEY`) and
rename that variable later without a code change. Absent, the vendor's conventional name applies.
A named variable that is empty refuses the start: a paid call must never fall back silently to
another project's key. The default name may be empty, as before; a vendor model body then fails
when it is built. Only the variable's name is ever logged or recorded.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from mission_control.application.edge.edge_codes import edge_refusal
from mission_control.bootstrap.process_settings import ProcessSettings
from mission_control.bootstrap.serving import RefusedToStart

Vendor = Literal["openai", "anthropic"]

DEFAULT_VARIABLES: Mapping[Vendor, str] = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
}
SELECTORS: Mapping[Vendor, str] = {
    "openai": "MC_OPENAI_KEY_VARIABLE",
    "anthropic": "MC_ANTHROPIC_KEY_VARIABLE",
}


@dataclass(frozen=True)
class VendorKey:
    vendor: Vendor
    variable: str  # the variable's name: safe to log and to record
    value: str | None  # never logged

    def __repr__(self) -> str:
        state = "set" if self.value else "absent"
        return f"VendorKey(vendor={self.vendor!r}, variable={self.variable!r}, {state})"


def key_variable(vendor: Vendor, settings: ProcessSettings) -> str:
    return settings.values.get(SELECTORS[vendor]) or DEFAULT_VARIABLES[vendor]


def vendor_key(
    vendor: Vendor, settings: ProcessSettings, environment: Mapping[str, str]
) -> VendorKey:
    """The key the work process gives the model factory for `vendor`."""
    variable = key_variable(vendor, settings)
    value = environment.get(variable) or None
    if value is None and SELECTORS[vendor] in settings.values:
        raise RefusedToStart(
            edge_refusal(
                "REQUEST_INVALID",
                "work",
                reason="missing_field",
                why_key="setting_missing",
                setting=variable,
            )
        )
    return VendorKey(vendor, variable, value)
