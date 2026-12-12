"""Parse the address ladder used for session record reads (07 section 7.6)."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class ReadAddress:
    address: str
    entry: int | None


_PART = re.compile(r"[a-z][a-z0-9_]*(?::[A-Za-z0-9_.-]+)?")
_ITEM_PART = re.compile(r"item:(?:[A-Za-z0-9_-]|%[0-9A-F]{2})+")
_ORDER = {"attempt": 1, "session": 2, "sub": 3, "entry": 4}
# A read address goes below a unit (up to 900 characters) to its attempt, session and entry.
MAX_READ_ADDRESS = 1200


def parse_read_address(address: str) -> ReadAddress | None:
    if not address:
        return ReadAddress("", None)
    if len(address) > MAX_READ_ADDRESS:
        return None
    level = 0
    parts = address.split("/")
    for part in parts:
        if not _PART.fullmatch(part) and not _ITEM_PART.fullmatch(part):
            return None
        head, colon, value = part.partition(":")
        new_level = _ORDER.get(head, 0) if colon else 0
        if new_level < level or (new_level == level and level not in (0, 3)):
            return None
        level = new_level
        if level in (1, 2, 4) and (not value.isascii() or not value.isdecimal() or int(value) < 1):
            return None
    if level == 4:
        return ReadAddress("/".join(parts[:-1]), int(value))
    return ReadAddress(address, None)
