from datetime import UTC, datetime, timedelta

from domain.bar_status import ContractCoverage, best_by_symbol, market_wide_gap
from domain.calendar import MinuteRange, WeeklySchedule

MINUTE = timedelta(minutes=1)
START = datetime(2026, 1, 5, 15, tzinfo=UTC)


def coverage(
    symbol: str,
    minutes: int,
    *,
    bar_count: int = 100,
    start: datetime = START,
    expiry: str = "2026-03",
) -> ContractCoverage:
    return ContractCoverage(
        symbol,
        expiry,
        bar_count,
        (MinuteRange(start, start + minutes * MINUTE),),
    )


def test_fifteen_minute_gap_in_two_symbols_is_market_wide(schedule: WeeklySchedule) -> None:
    entries = (coverage("AAA", 15), coverage("BBB", 15))

    assert market_wide_gap(entries, schedule.market_wide_gap_minutes) is True


def test_fourteen_minute_gap_is_not_market_wide(schedule: WeeklySchedule) -> None:
    entries = (coverage("AAA", 14), coverage("BBB", 14))

    assert market_wide_gap(entries, schedule.market_wide_gap_minutes) is False


def test_gap_in_one_symbol_is_not_market_wide(schedule: WeeklySchedule) -> None:
    entries = (coverage("AAA", 15), coverage("BBB", 5))

    assert market_wide_gap(entries, schedule.market_wide_gap_minutes) is False


def test_duplicate_symbol_is_not_two_symbols(schedule: WeeklySchedule) -> None:
    entries = (coverage("AAA", 15), coverage("AAA", 15, expiry="2026-06"))

    assert market_wide_gap(entries, schedule.market_wide_gap_minutes) is False


def test_only_the_best_covered_contract_of_each_symbol_counts() -> None:
    entries = (
        coverage("AAA", 15, bar_count=10),
        coverage("AAA", 14, bar_count=100, expiry="2026-06"),
        coverage("BBB", 14),
    )

    selected = best_by_symbol(entries)

    assert tuple(item.bar_count for item in selected) == (100, 100)
    assert market_wide_gap(entries, 15) is False
