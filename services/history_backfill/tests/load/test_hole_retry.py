from __future__ import annotations

import json
from datetime import UTC, date, datetime

import pytest
from backfill_support import NS_PER_MINUTE, TEST_SYMBOL, bar, session_bounds
from contracts.reference import ReferenceData
from domain.bar_quality import bar_datetime
from domain.bar_status import DayStatus
from domain.bars import to_ns
from domain_bus import DomainLoadBus, contract_for, trading_days
from history_backfill.fetch import FetchOutcome, FetchResult
from load_support import sessions_between
from test_contract_start import FirstBarFetcher, _run
from test_initial_load import RunOptions, run_load, statuses_for

NOW_NS = to_ns(datetime(2026, 12, 30, 12, tzinfo=UTC))
PENDING = (
    date(2026, 4, 6),
    date(2026, 4, 7),
    date(2026, 4, 8),
    date(2026, 4, 9),
    date(2026, 4, 10),
)
MISSING_RUN = (date(2026, 4, 7), date(2026, 4, 8))
ONE_MISSING = (date(2026, 4, 7),)
BARS_PER_DAY = 3
NEWER = "2026-04"
DAY_NS = 24 * 3600 * 1_000_000_000
DAYS_IN_MONTH = 31


class HoleFetcher:
    """Omits one run of open days from the wide request; a narrow retry decides the rest."""

    def __init__(self, reference: ReferenceData, missing: tuple[date, ...], fill: bool) -> None:
        self.reference = reference
        self.missing = frozenset(missing)
        self.fill = fill
        self.calls: list[tuple[str, int, int]] = []
        self.omitted = False

    async def fetch(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        return await self.fetch_range(symbol, expiry, start, end)

    async def fetch_range(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        self.calls.append((expiry, start, end))
        days = sessions_between(self.reference, symbol, start, end)
        missing_here = [day for day in days if day in self.missing]
        if not self.omitted and missing_here and len(days) > 1:
            self.omitted = True
            days = [day for day in days if day not in self.missing]
        elif len(days) == 1 and days[0] in self.missing and not self.fill:
            days = []
        bars = []
        for day in days:
            day_start, _ = session_bounds(self.reference, day)
            bars.extend(
                bar(day_start + index * NS_PER_MINUTE, symbol=symbol, expiry=expiry)
                for index in range(BARS_PER_DAY)
            )
        outcome = FetchOutcome(True, True, True, 1, NOW_NS)
        return FetchResult(tuple(bars), outcome)


def _statuses(reference: ReferenceData, pending: tuple[date, ...]) -> dict:
    return statuses_for(
        reference,
        {NEWER: lambda day: DayStatus.NO_DATA if day in pending else DayStatus.FINAL},
    )


def _logs(capsys: pytest.CaptureFixture[str]) -> list[dict[str, object]]:
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def test_a_month_with_a_missing_open_run_is_completed_by_the_second_requests(
    load_reference: ReferenceData, capsys: pytest.CaptureFixture[str]
) -> None:
    fetcher = HoleFetcher(load_reference, MISSING_RUN, fill=True)

    bus, _ = run_load(
        load_reference,
        _statuses(load_reference, PENDING),
        RunOptions(earliest={TEST_SYMBOL: PENDING[0]}, fetcher=fetcher),
    )

    assert set(PENDING) <= {date.fromisoformat(item.trade_date) for item in bus.finals}
    for missing in MISSING_RUN:
        narrow = session_bounds(load_reference, missing)
        assert any((start, end) == narrow for _, start, end in fetcher.calls)
    entries = _logs(capsys)
    for missing in MISSING_RUN:
        assert any(
            item["event"] == "first_answer_short"
            and item["trade_date"] == missing.isoformat()
            and item["bars"] == BARS_PER_DAY
            for item in entries
        )


def test_a_truly_empty_day_is_asked_again_only_once(
    load_reference: ReferenceData, capsys: pytest.CaptureFixture[str]
) -> None:
    fetcher = HoleFetcher(load_reference, ONE_MISSING, fill=False)

    bus, _ = run_load(
        load_reference,
        _statuses(load_reference, PENDING),
        RunOptions(earliest={TEST_SYMBOL: PENDING[0]}, fetcher=fetcher),
    )

    narrow = session_bounds(load_reference, ONE_MISSING[0])
    asks = [call for call in fetcher.calls if (call[1], call[2]) == narrow]
    assert len(asks) == 1
    entries = _logs(capsys)
    assert sum(1 for item in entries if item["event"] == "day_reasked_empty") == 1
    assert ONE_MISSING[0].isoformat() in {item.trade_date for item in bus.finals}


def test_walk_past_the_start_of_the_data_does_not_ask_day_by_day(
    load_reference: ReferenceData,
) -> None:
    reference = load_reference
    contract = contract_for(reference, TEST_SYMBOL, NEWER)
    days = trading_days(reference, contract)
    first_day = next(day for day in days if day >= date(2025, 11, 3))
    fetcher = FirstBarFetcher(reference, {NEWER: session_bounds(reference, first_day)[0]})
    store_bus = DomainLoadBus(reference, bar_datetime(NOW_NS))

    _run(reference, store_bus, fetcher, floor={TEST_SYMBOL: date(2025, 1, 1)})

    wide: list[tuple[int, int]] = []
    narrow: list[tuple[int, int]] = []
    for expiry, start, end in fetcher.calls:
        if expiry != NEWER:
            continue
        (wide if end - start > 3 * DAY_NS else narrow).append((start, end))
    assert len(wide) > 1
    assert len(narrow) <= DAYS_IN_MONTH
