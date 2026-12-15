from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import cast

from backfill_support import TEST_SYMBOL, client_config, make_market, reference_from, windows_for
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
from load_support import LoadBus, days_with_status

NOW_NS = to_ns(datetime(2026, 12, 30, 12, tzinfo=UTC))
TRIES = 3
LIMIT = 2
RETRY = RetryConfig(first_wait=0.001, factor=2.0, tries=TRIES)
NEWEST_DAYS = (date(2026, 4, 6), date(2026, 4, 2), date(2026, 4, 1))
OLDER_DAYS = (date(2026, 1, 5), date(2026, 1, 2))
FLOOR = {TEST_SYMBOL: date(2026, 1, 1)}
DOWN = FetchOutcome(False, False, False, TRIES, NOW_NS)
TIMEOUT = FetchOutcome(False, True, False, TRIES, NOW_NS)
ANSWER = FetchOutcome(True, True, True, 1, NOW_NS)


class ScriptedFetcher:
    """Answers request n with outcome n (one request per month range); the last outcome repeats."""

    def __init__(self, outcomes: list[FetchOutcome]) -> None:
        self.outcomes = outcomes
        self.calls: list[tuple[str, str, int, int]] = []

    async def fetch(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        self.calls.append((symbol, expiry, start, end))
        return FetchResult((), self.outcomes[min(len(self.calls), len(self.outcomes)) - 1])

    async def fetch_range(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        return await self.fetch(symbol, expiry, start, end)


class IncompleteClient:
    """A client whose every history request ends with an incomplete reply."""

    def __init__(self) -> None:
        self.events: asyncio.Queue[object] = asyncio.Queue()
        self.requests = 0

    async def history(self, symbol: str, expiry: str, start: int, end: int) -> tuple[object, ...]:
        self.requests += 1
        raise HistoryIncompleteError(self.requests, "missing end marker")


class BridgeOSErrorClient:
    """A client whose history write fails at the transport layer with an OSError."""

    def __init__(self) -> None:
        self.events: asyncio.Queue[object] = asyncio.Queue()
        self.requests = 0

    async def history(self, symbol: str, expiry: str, start: int, end: int) -> tuple[object, ...]:
        self.requests += 1
        raise OSError("bridge writer failed")


def _clock() -> int:
    return NOW_NS


async def _no_sleep(seconds: float) -> None:
    return None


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


def _run(reference: ReferenceData, bus: LoadBus, fetcher: object) -> bool:
    store = StoreClient(bus, reference.registry)
    alerts = AlertPublisher(bus)
    observer = FetchObserver(cast(DayFetcher, fetcher), TRIES)
    backfill = DayBackfill(observer, store, alerts, windows_for(reference), _clock)
    planner = LoadPlanner(store, windows_for(reference), FLOOR, _clock, 1)
    watch = BridgeWatch(observer, AlertReporter(alerts, _clock), LIMIT)
    return asyncio.run(InitialLoad(planner, backfill, observer, watch).run())


def _alerts(bus: LoadBus) -> list[object]:
    return [decode_alert(payload) for _, payload in bus.published]


def test_bridge_down_stops_the_load_after_the_limit_and_alerts(load_reference: ReferenceData) -> None:
    bus = _bus(load_reference)
    fetcher = ScriptedFetcher([DOWN])

    completed = _run(load_reference, bus, fetcher)

    assert completed is False
    assert [call[1] for call in fetcher.calls] == [
        "2026-04",
        "2026-01",
    ]  # one range per contract, then the stop
    alerts = _alerts(bus)
    assert [alert.kind for alert in alerts] == [AlertKind.BRIDGE_UNREACHABLE]
    assert (alerts[0].contract.symbol, alerts[0].contract.expiry) == (TEST_SYMBOL, "2026-01")
    assert alerts[0].trade_date == OLDER_DAYS[1].isoformat()
    assert "2 bridge requests failed in a row" in alerts[0].detail
    assert bus.finals == []


def test_the_next_start_resumes_the_load_where_it_stopped(load_reference: ReferenceData) -> None:
    bus = _bus(load_reference)
    _run(load_reference, bus, ScriptedFetcher([DOWN]))
    healthy = ScriptedFetcher([ANSWER])

    completed = _run(load_reference, bus, healthy)

    assert completed is True
    assert [call[1] for call in healthy.calls] == ["2026-04", "2026-01"]
    assert len(bus.finals) == len(NEWEST_DAYS) + len(OLDER_DAYS)


def test_a_good_answer_between_failures_keeps_the_load_going(load_reference: ReferenceData) -> None:
    fetcher = ScriptedFetcher([DOWN, ANSWER])

    completed = _run(load_reference, _bus(load_reference), fetcher)

    assert completed is True
    assert [call[1] for call in fetcher.calls] == ["2026-04", "2026-01"]


def test_timeouts_in_a_row_stop_the_load_at_the_limit_and_alert(load_reference: ReferenceData) -> None:
    bus = _bus(load_reference)
    fetcher = ScriptedFetcher([TIMEOUT])

    completed = _run(load_reference, bus, fetcher)

    assert completed is False
    assert len(fetcher.calls) == LIMIT
    alerts = _alerts(bus)
    assert alerts[0].trade_date == OLDER_DAYS[1].isoformat()


def test_a_timeout_range_between_good_answers_does_not_stop_the_load(load_reference: ReferenceData) -> None:
    fetcher = ScriptedFetcher([ANSWER, TIMEOUT])

    completed = _run(load_reference, _bus(load_reference), fetcher)

    assert completed is True
    assert [call[1] for call in fetcher.calls] == ["2026-04", "2026-01"]


def test_incomplete_history_on_every_request_stops_the_load_and_alerts(load_reference: ReferenceData) -> None:
    bus = _bus(load_reference)
    client = IncompleteClient()
    fetcher = DayFetcher(cast(BridgeClient, client), _clock, _no_sleep, RETRY)

    completed = _run(load_reference, bus, fetcher)

    assert completed is False
    assert client.requests == LIMIT * TRIES
    assert [alert.kind for alert in _alerts(bus)] == [AlertKind.BRIDGE_UNREACHABLE]


def test_bridge_transport_error_mid_load_is_reported_as_bridge_not_store(
    load_reference: ReferenceData,
) -> None:
    bus = _bus(load_reference)
    client = BridgeOSErrorClient()
    fetcher = DayFetcher(cast(BridgeClient, client), _clock, _no_sleep, RETRY)

    completed = _run(load_reference, bus, fetcher)

    assert completed is False
    assert client.requests > 0
    assert [alert.kind for alert in _alerts(bus)] == [AlertKind.BRIDGE_UNREACHABLE]


def test_data_disconnected_on_every_request_stops_the_load_and_alerts(tmp_path: Path) -> None:
    market = make_market(tmp_path / "market", months=(1, 4))
    reference = reference_from(market)
    bus = _bus(reference)
    config = replace(
        FakeConfig(behavior=HistoryBehavior.ERROR, history_error_code=BridgeErrorCode.DATA_DISCONNECTED),
        registry=reference.registry,
    )

    async def scenario() -> tuple[bool, FakeBridge]:
        bridge = FakeBridge(config)
        port = await bridge.start()
        client = BridgeClient(client_config(market, port, history_timeout=2.0))
        await client.connect()
        try:
            store = StoreClient(bus, reference.registry)
            observer = FetchObserver(DayFetcher(client, _clock, _no_sleep, RETRY), TRIES)
            alerts = AlertPublisher(bus)
            backfill = DayBackfill(observer, store, alerts, windows_for(reference), _clock)
            planner = LoadPlanner(store, windows_for(reference), FLOOR, _clock, 1)
            watch = BridgeWatch(observer, AlertReporter(alerts, _clock), LIMIT)
            completed = await InitialLoad(planner, backfill, observer, watch).run()
        finally:
            await client.close()
            await bridge.stop()
        return completed, bridge

    completed, bridge = asyncio.run(scenario())

    requests = [message for message in bridge.received if isinstance(message, HistoryRequest)]
    assert completed is False
    assert len(requests) == LIMIT * TRIES
    assert [alert.kind for alert in _alerts(bus)] == [AlertKind.BRIDGE_UNREACHABLE]
