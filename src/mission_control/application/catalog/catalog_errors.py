"""Convert expected catalog errors to refusals.

The catalog domain supplies this converter to materialization. Workflow publication also calls
it when publishing a workflow.
"""

from mission_control.application.edge.edge_codes import fingerprint
from mission_control.application.ports.catalog_port import CatalogRefused
from mission_control.domain.catalog.catalog_codes import CATALOG_CODES, WHAT
from mission_control.domain.catalog.catalog_items import ItemRefused
from mission_control.domain.engine.compiler.findings import Refusal, Remedy
from mission_control.domain.engine.compiler.manifest_types import JsonPointer
from mission_control.domain.search.provider_checks import PROVIDER_CODES

CATALOG_ERROR_TYPES = (CatalogRefused, ItemRefused)
_CODES = {entry.code: entry for entry in (*CATALOG_CODES, *PROVIDER_CODES)}


def catalog_refusal(error: Exception) -> Refusal:
    """Render an expected failure using the registered catalog or provider code.

    Args:
        error: The exception raised when a catalog operation cannot proceed.

    Returns:
        The refusal with the registered meaning, remedy and fingerprint.

    Raises:
        TypeError: The exception is outside the catalog's expected errors.
    """
    if not isinstance(error, CatalogRefused | ItemRefused):
        raise TypeError(f"catalog_refusal maps CatalogRefused and ItemRefused, not {error!r}")
    entry = _CODES[error.code]
    assert entry.kind is not None and entry.retry_safe is not None
    detail = dict(error.detail)
    detail["reason"] = error.reason
    pointer = str(detail.get("pointer", ""))
    reason = error.reason if entry.reasons else None
    text = WHAT.get(error.code, entry.meaning)
    explain = detail.pop("explain", None)  # a field's own allowed values, when the code is general
    return Refusal(
        code=error.code,
        reason=reason,
        where=JsonPointer(pointer),
        what=text.format_map(detail) + (f" {explain}" if explain else ""),
        why=entry.meaning.format_map(detail),
        retry_safe=entry.retry_safe,
        remedy=Remedy(entry.what_to_change),
        see=f"refusal:{error.code}",
        kind=entry.kind,
        fingerprint=fingerprint(error.code, reason, pointer, None),
    )
