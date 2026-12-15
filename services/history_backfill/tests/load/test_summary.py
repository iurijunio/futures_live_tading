from __future__ import annotations

import json
from datetime import date, timedelta

import pytest
from backfill_support import TEST_SYMBOL, session_bounds, status_day
from contracts.bar_store import MinuteRange, MinuteStatusRange, StatusDay
from contracts.reference import ReferenceData
from domain.bar_quality import bar_datetime
from domain.bar_status import DayStatus, MinuteStatus
from domain.bars import NS_PER_MINUTE
from domain.calendar import expected_minutes
from domain_bus import DomainLoadBus
from history_backfill.load.summary import summarize
from test_contract_start import NOW_NS, FirstBarFetcher, _first_bar, _run

FIRST = date(2026, 3, 2)
SECOND = date(2026, 3, 3)
THIRD = date(2026, 3, 4)
BARS_PER_DAY = 5
DAYS_WITH_BARS = 2


def _with_bars(day: date, status: DayStatus, final: bool) -> StatusDay:
    start = 0
    ranges = [MinuteRange(start=start, end=start + BARS_PER_DAY * NS_PER_MINUTE)]
    minutes = [MinuteStatusRange(status=MinuteStatus.BAR, ranges=ranges)]
    return status_day(day, status, minutes=minutes, final=final)


def test_summary_counts_only_minutes_that_hold_a_bar() -> None:
    day = status_day(
        FIRST,
        DayStatus.FINAL_WITH_GAPS,
        final=True,
        minutes=[
            MinuteStatusRange(MinuteStatus.BAR, [MinuteRange(start=0, end=BARS_PER_DAY * NS_PER_MINUTE)]),
            MinuteStatusRange(
                MinuteStatus.MISSING,
                [MinuteRange(start=BARS_PER_DAY * NS_PER_MINUTE, end=20 * NS_PER_MINUTE)],
            ),
            MinuteStatusRange(
                MinuteStatus.NO_BAR_REPORTED, [MinuteRange(start=20 * NS_PER_MINUTE, end=30 * NS_PER_MINUTE)]
            ),
        ],
    )

    found = summarize([day])

    assert found.bars == BARS_PER_DAY


def test_summary_counts_days_bars_and_the_first_and_last_day_with_bars() -> None:
    days = [
        _with_bars(FIRST, DayStatus.FINAL, final=True),
        _with_bars(SECOND, DayStatus.COMPLETE, final=False),
        status_day(THIRD, DayStatus.FINAL_NO_DATA, final=True),
    ]

    found = summarize(days)

    assert found.days_with_bars == DAYS_WITH_BARS
    assert found.bars == DAYS_WITH_BARS * BARS_PER_DAY
    assert (found.first_day, found.last_day) == (FIRST, SECOND)
    assert found.days_not_final == 1  # SECOND is complete but not marked final


def test_summary_of_a_contract_without_bars_has_no_first_or_last_day() -> None:
    found = summarize([status_day(FIRST, DayStatus.FINAL_NO_DATA, final=True)])

    assert (found.days_with_bars, found.bars) == (0, 0)
    assert (found.first_day, found.last_day) == (None, None)
    assert found.days_not_final == 0


def test_closed_and_expired_days_are_not_counted_as_not_final() -> None:
    days = [status_day(FIRST, DayStatus.CLOSED), status_day(SECOND, DayStatus.EXPIRED)]

    assert summarize(days).days_not_final == 0


def _session_day(reference: ReferenceData, ts: int) -> str:
    """The trade date whose session holds the bar: the day the store counts it under."""
    schedule = reference.calendar_groups[reference.registry.get(TEST_SYMBOL).calendar_group]
    day = bar_datetime(ts).date() - timedelta(days=1)
    while True:
        if expected_minutes(day, schedule):
            start, end = session_bounds(reference, day)
            if start <= ts < end:
                return day.isoformat()
        day += timedelta(days=1)


def test_the_initial_load_logs_one_summary_line_per_contract_from_the_stored_writes(
    load_reference: ReferenceData,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The line counts what the load stored, including bars older than one cycle before the expiry."""
    reference = load_reference
    bus = DomainLoadBus(reference, bar_datetime(NOW_NS))
    older = session_bounds(reference, date(2025, 2, 3))[0]  # more than one cycle before the 2026-04 expiry
    first = {"2026-04": _first_bar(reference, "2026-04"), "2026-01": older}

    _run(reference, bus, FirstBarFetcher(reference, first))

    lines = [
        json.loads(line) for line in capsys.readouterr().out.splitlines() if '"contract_summary"' in line
    ]
    by_expiry = {line["expiry"]: line for line in lines}
    assert set(by_expiry) >= {"2026-04", "2026-01"}
    for expiry in ("2026-04", "2026-01"):
        written = [write for write in bus.writes if write.contract.expiry == expiry]
        bars = [item for write in written for item in write.bars]
        stored_days = {_session_day(reference, item.ts) for item in bars}
        stored_bars = len(bars)
        line = by_expiry[expiry]
        assert line["days_with_bars"] == len(stored_days)
        assert line["bars"] == stored_bars
        assert line["first_day"] == min(stored_days)
        assert line["last_day"] == max(stored_days)
