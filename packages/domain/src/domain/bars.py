"""Bar time constants shared by the domain and its callers."""

from datetime import UTC, datetime, timedelta

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
NS_PER_MICROSECOND = 1_000
NS_PER_MINUTE = 60_000_000_000


def to_ns(value: datetime) -> int:
    """Converts a timezone-aware datetime to nanoseconds since the Unix epoch."""
    return (value - EPOCH) // timedelta(microseconds=1) * NS_PER_MICROSECOND
