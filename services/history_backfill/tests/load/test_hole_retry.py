from __future__ import annotations

from datetime import UTC, date, datetime

from backfill_support import TEST_SYMBOL, session_bounds
from contracts.reference import ReferenceData
from domain.bar_quality import bar_datetime
from domain.bars import to_ns
from domain_bus import DomainLoadBus, contract_for, trading_days
from test_contract_start import FirstBarFetcher, _run

NOW_NS = to_ns(datetime(2026, 12, 30, 12, tzinfo=UTC))
NEWER = "2026-04"
DAY_NS = 24 * 3600 * 1_000_000_000
DAYS_IN_MONTH = 31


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
