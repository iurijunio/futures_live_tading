from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from backfill_support import NS_PER_MINUTE, TEST_SYMBOL, bar, make_market, reference_from, session_bounds
from contracts.reference import ReferenceData
from domain.bar_status import DayStatus
from domain.bars import to_ns
from history_backfill.fetch import FetchOutcome, FetchResult
from test_initial_load import RunOptions, run_load, statuses_for

NOW_NS = to_ns(datetime(2026, 12, 30, 12, tzinfo=UTC))
NEWER = "2026-04"
PENDING = (date(2026, 4, 1), date(2026, 4, 2), date(2026, 4, 6))
CLOSED = date(2026, 4, 3)
CLOSED_BARS = 3


class ClosedBarFetcher:
    def __init__(self, reference: ReferenceData) -> None:
        self.reference = reference

    async def fetch(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        return await self.fetch_range(symbol, expiry, start, end)

    async def fetch_range(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        bars = []
        for day in (*PENDING, CLOSED):
            day_start, _ = session_bounds(self.reference, day)
            bars.extend(
                bar(day_start + index * NS_PER_MINUTE, symbol=symbol, expiry=expiry)
                for index in range(CLOSED_BARS)
            )
        return FetchResult(tuple(bars), FetchOutcome(True, True, True, 1, NOW_NS))


def test_bars_on_a_closed_day_are_logged_once_per_contract_and_day(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    market = make_market(tmp_path / "market", months=(1, 4))
    holidays = market / "holidays" / "equity_index.toml"
    holidays.write_text(
        holidays.read_text(encoding="utf-8").replace(
            '2026-04-03, kind = "early_close"', '2026-04-03, kind = "holiday_closed"'
        ),
        encoding="utf-8",
    )
    reference = reference_from(market)
    statuses = statuses_for(
        reference,
        {
            NEWER: lambda day: (
                DayStatus.CLOSED
                if day == CLOSED
                else DayStatus.NO_DATA
                if day in PENDING
                else DayStatus.FINAL
            )
        },
    )

    bus, _ = run_load(
        reference,
        statuses,
        RunOptions(earliest={TEST_SYMBOL: PENDING[0]}, fetcher=ClosedBarFetcher(reference)),
    )
    closed_start, closed_end = session_bounds(reference, CLOSED)
    entries = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    logged = [
        item
        for item in entries
        if item.get("event") == "bars_on_closed_day" and item["trade_date"] == CLOSED.isoformat()
    ]

    assert len(logged) == 1
    assert logged[0]["count"] == CLOSED_BARS
    assert logged[0]["first_ts"] == closed_start
    assert logged[0]["last_ts"] == closed_start + (CLOSED_BARS - 1) * NS_PER_MINUTE
    assert logged[0]["contract"] == {"symbol": TEST_SYMBOL, "expiry": NEWER}
    assert bus.writes
    assert not any(closed_start <= item.ts < closed_end for write in bus.writes for item in write.bars)
