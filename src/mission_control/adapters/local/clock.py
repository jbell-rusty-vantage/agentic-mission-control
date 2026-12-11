"""Supply UTC time to the API's launch gate and request verifier."""

from datetime import UTC, datetime


class SystemClock:
    """Read the host clock for launch timestamps and credential verification."""

    def now(self) -> datetime:
        """Return the current time in UTC."""
        return datetime.now(UTC)
