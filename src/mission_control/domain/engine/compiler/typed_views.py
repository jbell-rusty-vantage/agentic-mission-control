"""The typed views 03's passes read of a catalog item's body (7.6, "What 03 reads of a catalog
item's body"; proposed to 08, O-03-23), each read in one place. Pure."""

from __future__ import annotations

from mission_control.domain.engine.compiler.compile_types import CatalogItem, TransferProfile

TRANSFER_LIMITS = ("inline_limit_bytes", "largest_digest_bytes", "largest_index_line_bytes")


def view_transfer_profile(item: CatalogItem | None) -> TransferProfile | None:
    """A transfer profile's three limits, in bytes; None when the item gives no such view."""
    if item is None:
        return None
    limits = [item.body.get(name) for name in TRANSFER_LIMITS]
    numbers = [v for v in limits if isinstance(v, int) and not isinstance(v, bool)]
    if len(numbers) != len(TRANSFER_LIMITS):
        return None
    inline, digest, line = numbers
    return TransferProfile(item.ref, item.hash, inline, digest, line)
