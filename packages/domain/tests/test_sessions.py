from datetime import UTC, date, datetime

import pytest
from domain.sessions import NEW_YORK, trading_day


def utc_at(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    local = datetime(year, month, day, hour, minute, tzinfo=NEW_YORK)
    return local.astimezone(UTC)


@pytest.mark.parametrize(
    ("local_time", "expected"),
    [
        ((2025, 1, 6, 16, 59), date(2025, 1, 6)),
        ((2025, 1, 6, 18, 0), date(2025, 1, 7)),
        ((2025, 1, 5, 18, 0), date(2025, 1, 6)),
        ((2025, 1, 7, 9, 30), date(2025, 1, 7)),
        ((2025, 7, 14, 18, 0), date(2025, 7, 15)),
        ((2025, 7, 15, 16, 0), date(2025, 7, 15)),
    ],
)
def test_regular_sessions(local_time: tuple[int, int, int, int, int], expected: date) -> None:
    assert trading_day(utc_at(*local_time)) == expected


@pytest.mark.parametrize(
    "local_time",
    [
        (2025, 1, 6, 17, 0),
        (2025, 1, 6, 17, 30),
        (2025, 1, 4, 12, 0),
        (2025, 1, 4, 19, 0),
        (2025, 1, 5, 12, 0),
        (2025, 1, 3, 17, 30),
        (2025, 1, 3, 18, 0),
    ],
)
def test_break_and_weekend_have_no_trading_day(local_time: tuple[int, int, int, int, int]) -> None:
    assert trading_day(utc_at(*local_time)) is None


@pytest.mark.parametrize(
    ("sunday", "expected"),
    [
        (date(2025, 3, 9), date(2025, 3, 10)),
        (date(2025, 11, 2), date(2025, 11, 3)),
    ],
)
def test_dst_switch_days_open_the_next_trading_day(sunday: date, expected: date) -> None:
    sunday_open = utc_at(sunday.year, sunday.month, sunday.day, 18, 0)
    monday_close = utc_at(expected.year, expected.month, expected.day, 16, 59)
    assert trading_day(sunday_open) == expected
    assert trading_day(monday_close) == expected


def test_naive_timestamp_is_rejected() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        trading_day(datetime(2025, 1, 6, 15, 0))
