from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import cast

from backfill_support import TEST_SYMBOL, client_config, make_market, reference_from, session_bounds
from bridge_client import BridgeClient, FakeBridge, FakeConfig, HistoryBehavior, HistoryIncompleteError
from contracts.alerts import AlertKind, decode_alert
from contracts.bridge import BridgeErrorCode, HistoryRequest
from contracts.reference import ReferenceData
from domain.bar_status import DayStatus
from domain.bars import to_ns
from domain.expiry import Contract, ExpiryCalendar, generate_contracts
from history_backfill.config import RetryConfig
from history_backfill.day import DayBackfill
from history_backfill.fetch import DayFetcher, FetchOutcome, FetchResult
from history_backfill.load import BridgeWatch, InitialLoad, LoadPlanner
from history_backfill.schedule import AlertReporter, FetchObserver
from history_backfill.store import AlertPublisher, StoreClient
from load_support import LoadBus, LoadFetcher, days_with_status

NOW_NS = to_ns(datetime(2026, 12, 30, 12, tzinfo=UTC))
TRIES = 3
LIMIT = 2
RETRY = RetryConfig(first_wait=0.001, factor=2.0, tries=TRIES)
NEWEST_DAYS = (date(2026, 4, 6), date(2026, 4, 2), date(2026, 4, 1))
OLDER_DAYS = (date(2026, 1, 5), date(2026, 1, 2))
FLOOR = {TEST_SYMBOL: date(2026, 1, 1)}


def _clock() -> int:
    return NOW_NS


async def _no_sleep(seconds: float) -> None:
    return None


DOWN = FetchOutcome(False, False, False, TRIES, NOW_NS)
TIMEOUT = FetchOutcome(False, True, False, TRIES, NOW_NS)
ANSWER = FetchOutcome(True, True, True, 1, NOW_NS)


class ScriptedFetcher:
    """Answers request n with outcome n; the last outcome repeats."""

    def __init__(self, outcomes: list[FetchOutcome]) -> None:
        self.outcomes = outcomes
        self.calls: list[tuple[str, str, int, int]] = []

    async def fetch(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        self.calls.append((symbol, expiry, start, end))
        return FetchResult((), self.outcomes[min(len(self.calls), len(self.outcomes)) - 1])


class DownFetcher:
    """A bridge that answers nothing: every request ends incomplete after all its tries."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, int, int]] = []

    async def fetch(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        self.calls.append((symbol, expiry, start, end))
        return FetchResult((), FetchOutcome(False, False, False, TRIES, NOW_NS))


def _contracts(reference: ReferenceData) -> dict[str, Contract]:
    instrument = reference.registry.get(TEST_SYMBOL)
    group = instrument.calendar_group
    calendar = ExpiryCalendar(reference.calendar_groups[group], reference.holidays[group])
    return {item.expiry: item for item in generate_contracts(instrument, calendar, 2026, 2026)}


def _statuses(pending: tuple[date, ...]) -> Callable[[date], DayStatus]:
    return lambda day: DayStatus.NO_DATA if day in pending else DayStatus.FINAL


def _bus(reference: ReferenceData) -> LoadBus:
    contracts = _contracts(reference)
    statuses = {
        (TEST_SYMBOL, "2026-04"): days_with_status(reference, contracts["2026-04"], _statuses(NEWEST_DAYS)),
        (TEST_SYMBOL, "2026-01"): days_with_status(reference, contracts["2026-01"], _statuses(OLDER_DAYS)),
    }
    return LoadBus(reference.registry, statuses)


def _run(reference: ReferenceData, bus: LoadBus, fetcher: DownFetcher | LoadFetcher) -> bool:
    store = StoreClient(bus, reference.registry)
    alerts = AlertPublisher(bus)

    def clock() -> int:
        return NOW_NS

    observer = FetchObserver(fetcher, TRIES)
    backfill = DayBackfill(observer, store, alerts, reference, clock)
    planner = LoadPlanner(store, reference, FLOOR, clock)
    watch = BridgeWatch(observer, AlertReporter(alerts, clock), LIMIT)
    return asyncio.run(InitialLoad(planner, backfill, watch).run())


def _starts(reference: ReferenceData, days: tuple[date, ...]) -> list[int]:
    return [session_bounds(reference, day)[0] for day in days]


def test_bridge_down_stops_the_load_after_the_limit_and_alerts(load_reference: ReferenceData) -> None:
    bus = _bus(load_reference)
    fetcher = DownFetcher()

    completed = _run(load_reference, bus, fetcher)

    assert completed is False
    assert [call[:2] for call in fetcher.calls] == [(TEST_SYMBOL, "2026-04")] * LIMIT
    assert [call[2] for call in fetcher.calls] == _starts(load_reference, NEWEST_DAYS[:LIMIT])
    alerts = [decode_alert(payload) for _, payload in bus.published]
    assert [alert.kind for alert in alerts] == [AlertKind.BRIDGE_UNREACHABLE]
    assert (alerts[0].contract.symbol, alerts[0].contract.expiry) == (TEST_SYMBOL, "2026-04")
    assert alerts[0].trade_date == NEWEST_DAYS[LIMIT - 1].isoformat()
    assert "2 bridge requests failed in a row" in alerts[0].detail
    assert bus.finals == []


def test_the_next_start_resumes_the_load_where_it_stopped(load_reference: ReferenceData) -> None:
    bus = _bus(load_reference)
    _run(load_reference, bus, DownFetcher())
    healthy = LoadFetcher()

    completed = _run(load_reference, bus, healthy)

    assert completed is True
    assert [call[2] for call in healthy.calls] == _starts(load_reference, NEWEST_DAYS + OLDER_DAYS)
    assert len(bus.finals) == len(NEWEST_DAYS) + len(OLDER_DAYS)


def test_a_good_answer_between_failures_keeps_the_load_going(load_reference: ReferenceData) -> None:
    fetcher = ScriptedFetcher([DOWN, ANSWER, DOWN, ANSWER])

    completed = _run(load_reference, _bus(load_reference), fetcher)

    assert completed is True
    assert len(fetcher.calls) == len(NEWEST_DAYS) + len(OLDER_DAYS)


def test_failures_split_across_two_contracts_stop_the_load(load_reference: ReferenceData) -> None:
    bus = _bus(load_reference)
    fetcher = ScriptedFetcher([ANSWER, ANSWER, DOWN, DOWN])

    completed = _run(load_reference, bus, fetcher)

    assert completed is False
    assert [call[1] for call in fetcher.calls] == ["2026-04", "2026-04", "2026-04", "2026-01"]
    alerts = [decode_alert(payload) for _, payload in bus.published]
    assert alerts[0].contract is not None
    assert (alerts[0].contract.symbol, alerts[0].contract.expiry) == (TEST_SYMBOL, "2026-01")
    assert alerts[0].trade_date == OLDER_DAYS[0].isoformat()


def test_timeouts_in_a_row_stop_the_load_at_the_limit_and_alert(load_reference: ReferenceData) -> None:
    bus = _bus(load_reference)
    fetcher = ScriptedFetcher([TIMEOUT])

    completed = _run(load_reference, bus, fetcher)

    assert completed is False
    assert len(fetcher.calls) == LIMIT
    alerts = [decode_alert(payload) for _, payload in bus.published]
    assert alerts[0].trade_date == NEWEST_DAYS[LIMIT - 1].isoformat()


def test_a_timeout_day_between_good_days_does_not_stop_the_load(load_reference: ReferenceData) -> None:
    fetcher = ScriptedFetcher([ANSWER, TIMEOUT, ANSWER])

    completed = _run(load_reference, _bus(load_reference), fetcher)

    assert completed is True
    assert len(fetcher.calls) == len(NEWEST_DAYS) + len(OLDER_DAYS)


class IncompleteClient:
    """A client whose every history request ends with an incomplete reply."""

    def __init__(self) -> None:
        self.events: asyncio.Queue[object] = asyncio.Queue()
        self.requests = 0

    async def history(self, symbol: str, expiry: str, start: int, end: int) -> tuple[object, ...]:
        self.requests += 1
        raise HistoryIncompleteError(self.requests, "missing end marker")


def test_incomplete_history_on_every_request_stops_the_load_and_alerts(load_reference: ReferenceData) -> None:
    bus = _bus(load_reference)
    client = IncompleteClient()
    fetcher = DayFetcher(cast(BridgeClient, client), lambda: NOW_NS, _no_sleep, RETRY)

    completed = _run(load_reference, bus, fetcher)

    assert completed is False
    assert client.requests == LIMIT * RETRY.tries
    alerts = [decode_alert(payload) for _, payload in bus.published]
    assert [alert.kind for alert in alerts] == [AlertKind.BRIDGE_UNREACHABLE]
    assert alerts[0].trade_date == NEWEST_DAYS[LIMIT - 1].isoformat()


def test_data_disconnected_on_every_request_stops_the_load_and_alerts(
    tmp_path: Path,
) -> None:
    market = make_market(tmp_path / "market", months=(1, 4))
    reference = reference_from(market)
    bus = _bus(reference)
    config = replace(
        FakeConfig(behavior=HistoryBehavior.ERROR, history_error_code=BridgeErrorCode.DATA_DISCONNECTED),
        registry=reference.registry,
    )

    async def scenario() -> FakeBridge:
        bridge = FakeBridge(config)
        port = await bridge.start()
        client = BridgeClient(client_config(market, port, history_timeout=2.0))
        await client.connect()
        try:
            store = StoreClient(bus, reference.registry)
            observer = FetchObserver(DayFetcher(client, _clock, _no_sleep, RETRY), RETRY.tries)
            alerts = AlertPublisher(bus)
            backfill = DayBackfill(observer, store, alerts, reference, _clock)
            planner = LoadPlanner(store, reference, FLOOR, _clock)
            watch = BridgeWatch(observer, AlertReporter(alerts, _clock), LIMIT)
            assert await InitialLoad(planner, backfill, watch).run() is False
        finally:
            await client.close()
            await bridge.stop()
        return bridge

    bridge = asyncio.run(scenario())

    requests = [message for message in bridge.received if isinstance(message, HistoryRequest)]
    assert len(requests) == LIMIT * RETRY.tries
    alerts = [decode_alert(payload) for _, payload in bus.published]
    assert [alert.kind for alert in alerts] == [AlertKind.BRIDGE_UNREACHABLE]
    assert alerts[0].trade_date == NEWEST_DAYS[LIMIT - 1].isoformat()
