from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from backfill_support import (
    TEST_SYMBOL,
    bar,
    make_market,
    reference_from,
    session_bounds,
    status_day,
    status_result,
    windows_for,
)
from bridge_client import BridgeClientError, BridgeResponseError
from contracts.alerts import AlertKind
from contracts.bar_store import StatusReport, decode_message, encode_message
from contracts.bridge import BridgeErrorCode
from contracts.reference import ReferenceData
from daily_support import (
    BusOptions,
    DailyBus,
    SleepRecorder,
    StepClock,
    config_text,
    make_daily_market,
)
from domain.bar_quality import bar_datetime
from domain.bar_status import DayStatus
from domain.bars import NS_PER_MINUTE, to_ns
from domain.calendar import CalendarStatus, expected_minutes, session_close, trading_day
from domain.expiry import Contract, generate_contracts
from history_backfill.config import RetryConfig
from history_backfill.day import DayBackfill
from history_backfill.fetch import DayFetcher
from history_backfill.load import BridgeWatch, InitialLoad, LoadPlanner, LoadScope
from history_backfill.main import Dependencies, run
from history_backfill.schedule import AlertReporter, FetchObserver
from history_backfill.store import AlertPublisher, StoreClient
from history_backfill.windows import ContractWindow

DAY = date(2026, 4, 1)
UPDATE_DELAY = timedelta(hours=15)
NS_PER_SECOND = 1_000_000_000
FUTURE_FLOORS = ((TEST_SYMBOL, "2099-01-01"),)
MAX_CHECKS = 40
MONTHS = (1, 4, 7, 10)
TWO_CONTRACTS = 2
ARM_AT_SLEEP = 2


class StatusBus(DailyBus):
    """A store that reports every session day in the requested range, like bar_store does."""

    def __init__(self, registry: Any, reference: ReferenceData, options: BusOptions | None = None) -> None:
        super().__init__(registry, options)
        self.reference = reference

    async def request(self, subject: str, payload: bytes) -> bytes:
        message = decode_message(payload, self.registry)
        if not isinstance(message, StatusReport):
            return await super().request(subject, payload)
        reply = decode_message(await super().request(subject, payload), self.registry)
        known = {item.trade_date for item in reply.days}
        group = self.reference.registry.get(message.contract.symbol).calendar_group
        schedule = self.reference.calendar_groups[group]
        holidays = self.reference.holidays[group]
        days = list(reply.days)
        current = date.fromisoformat(message.first_trade_date)
        last = date.fromisoformat(message.last_trade_date)
        while current <= last:
            if (
                expected_minutes(current, schedule)
                and holidays.day_kind(current) is not CalendarStatus.HOLIDAY_CLOSED
                and current.isoformat() not in known
            ):
                days.append(status_day(current, DayStatus.NO_DATA))
            current += timedelta(days=1)
        days.sort(key=lambda item: item.trade_date)
        return encode_message(status_result(days), self.registry)


class ArmingSleep:
    """Advances to the next due and adds a contract once the first due has run."""

    def __init__(self, clock: StepClock, arm: Callable[[], None]) -> None:
        self.clock = clock
        self.arm = arm
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)
        self.clock.advance(seconds)
        if len(self.calls) == ARM_AT_SLEEP:
            self.arm()
            self.clock.advance(25 * 3600)


class ContractBridge:
    """Answers history for known expiries; one bar per minute, as the daily run expects."""

    def __init__(self, known: set[str], unknown: frozenset[str] = frozenset()) -> None:
        self.known = known
        self.unknown = unknown
        self.events: asyncio.Queue[Any] = asyncio.Queue()
        self.requests: list[tuple[str, str, int, int]] = []
        self.connect_calls = 0

    async def connect(self) -> None:
        self.connect_calls += 1

    async def close(self) -> None:
        return None

    async def history(self, symbol: str, expiry: str, start: int, end: int) -> tuple[Any, ...]:
        self.requests.append((symbol, expiry, start, end))
        if expiry in self.unknown:
            raise BridgeResponseError(1, BridgeErrorCode.UNKNOWN_CONTRACT, "unknown")
        if expiry not in self.known:
            return ()
        return tuple(
            bar(start + index * NS_PER_MINUTE, symbol=symbol, expiry=expiry)
            for index in range((end - start) // NS_PER_MINUTE)
        )


class FailWindowBridge(ContractBridge):
    """Fails the listed 1-based history requests, then answers normally."""

    def __init__(self, known: set[str], fail_from: int, fail_until: int) -> None:
        super().__init__(known)
        self.fail_from = fail_from
        self.fail_until = fail_until

    async def history(self, symbol: str, expiry: str, start: int, end: int) -> tuple[Any, ...]:
        if self.fail_from <= len(self.requests) + 1 <= self.fail_until:
            self.requests.append((symbol, expiry, start, end))
            raise BridgeClientError("bridge is not connected")
        return await super().history(symbol, expiry, start, end)


def contracts_of(reference: ReferenceData, year: int) -> tuple[Contract, ...]:
    instrument = reference.registry.get(TEST_SYMBOL)
    calendar = ContractWindow(reference).calendar(TEST_SYMBOL)
    return generate_contracts(instrument, calendar, year, year)


def close_at(reference: ReferenceData, day: date, symbol: str = TEST_SYMBOL) -> int:
    group = reference.registry.get(symbol).calendar_group
    close = session_close(day, reference.calendar_groups[group], reference.holidays[group])
    assert close is not None
    return to_ns(close + UPDATE_DELAY)


def day_of(reference: ReferenceData, start: int) -> date:
    group = reference.registry.get(TEST_SYMBOL).calendar_group
    return trading_day(bar_datetime(start), reference.calendar_groups[group]) or bar_datetime(start).date()


def alerts(bus: DailyBus, kind: AlertKind) -> list[Any]:
    return [item for item in bus.published if item[1].kind is kind]


def make_load(
    reference: ReferenceData,
    bridge: ContractBridge,
    bus: DailyBus,
    clock: StepClock,
    floors: dict[str, date] | None = None,
) -> InitialLoad:
    store = StoreClient(bus, reference.registry)
    observer = FetchObserver(
        DayFetcher(bridge, clock, SleepRecorder(clock), RetryConfig()), RetryConfig().tries
    )
    reporter = AlertReporter(AlertPublisher(bus), clock)
    backfill = DayBackfill(observer, store, reporter.alerts, windows_for(reference), clock)
    planner = LoadPlanner(store, windows_for(reference), floors or {TEST_SYMBOL: date(2026, 1, 1)}, clock, 1)
    return InitialLoad(planner, backfill, observer, BridgeWatch(observer, reporter, RetryConfig().tries))


def requested(bridge: ContractBridge, reference: ReferenceData, day: date) -> bool:
    start, end = session_bounds(reference, day)
    return any(
        req_start <= end and req_end >= start for _symbol, _expiry, req_start, req_end in bridge.requests
    )


def final_keys(bus: DailyBus, day: date) -> set[tuple[str, str]]:
    return {
        (item.contract.symbol, item.contract.expiry)
        for item in bus.finals
        if item.trade_date == day.isoformat()
    }


def asked_days(bridge: ContractBridge, reference: ReferenceData, expiry: str) -> set[date]:
    return {
        day_of(reference, start)
        for _symbol, found, start, end in bridge.requests
        if found == expiry and end - start > NS_PER_MINUTE
    }


@pytest.fixture
def case(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, ReferenceData, Path]:
    monkeypatch.setenv("NT_BRIDGE_TOKEN", "test-token")
    market_dir = tmp_path / "market"
    reference = reference_from(make_market(market_dir, months=MONTHS))
    config = tmp_path / "history_backfill.toml"
    return config, market_dir, reference, config_text(config, FUTURE_FLOORS)


def run_case(
    case: tuple[Path, Path, ReferenceData, Path],
    bridge: ContractBridge,
    bus: DailyBus,
    stop: Callable[[], bool],
    sleep: Any = None,
) -> None:
    _config, market_dir, reference, path = case
    clock = StepClock(close_at(reference, DAY) - NS_PER_SECOND)
    checks = [0]

    def bounded_stop() -> bool:
        checks[0] += 1
        return stop() or checks[0] > MAX_CHECKS

    deps = Dependencies(
        bridge_factory=lambda _config: bridge,
        bus_factory=lambda _url, _timeout: bus,
        clock=clock,
        sleep=sleep or SleepRecorder(clock),
        stop=bounded_stop,
    )
    assert run(path, market_dir, deps) == 0


def test_third_and_fourth_contracts_with_bars_on_the_day_are_updated(
    case: tuple[Path, Path, ReferenceData, Path],
) -> None:
    _config, _market_dir, reference, _path = case
    expected = {item.expiry for item in contracts_of(reference, 2026) if item.last_minute.date() >= DAY}
    bridge = ContractBridge({item.expiry for item in contracts_of(reference, 2026)})
    bus = StatusBus(reference.registry, reference)

    run_case(case, bridge, bus, lambda: len(final_keys(bus, DAY)) >= len(expected))

    assert final_keys(bus, DAY) >= {(TEST_SYMBOL, expiry) for expiry in expected}


def test_unknown_contract_between_two_that_trade_does_not_stop_the_walk(
    case: tuple[Path, Path, ReferenceData, Path],
) -> None:
    _config, _market_dir, reference, _path = case
    expiries = [item.expiry for item in contracts_of(reference, 2026)]
    middle, last = expiries[2], expiries[3]
    bridge = ContractBridge(set(expiries), frozenset({middle}))
    bus = StatusBus(reference.registry, reference)

    run_case(case, bridge, bus, lambda: bool(final_keys(bus, DAY)))

    assert {(TEST_SYMBOL, expiries[1]), (TEST_SYMBOL, last)} <= final_keys(bus, DAY)


def test_day_already_final_is_not_asked_again(case: tuple[Path, Path, ReferenceData, Path]) -> None:
    _config, _market_dir, reference, _path = case
    expiries = [item.expiry for item in contracts_of(reference, 2026)]
    bridge = ContractBridge(set(expiries))
    active = expiries[1]
    held = status_day(DAY, DayStatus.FINAL, final=True)
    options = BusOptions(status_days={(TEST_SYMBOL, active): (held,)})
    bus = StatusBus(reference.registry, reference, options)

    run_case(case, bridge, bus, lambda: bool(final_keys(bus, DAY)))

    assert DAY not in asked_days(bridge, reference, active)


def test_three_missed_daily_runs_are_caught_up_for_a_far_contract(
    case: tuple[Path, Path, ReferenceData, Path],
) -> None:
    _config, _market_dir, reference, _path = case
    far = contracts_of(reference, 2026)[2].expiry  # active_from is after the missed days
    missed = (date(2026, 2, 2), date(2026, 2, 3), date(2026, 2, 4))
    bridge = ContractBridge({item.expiry for item in contracts_of(reference, 2026)})
    held = status_day(date(2026, 1, 5), DayStatus.FINAL, final=True)
    options = BusOptions(status_days={(TEST_SYMBOL, far): (held,)})
    bus = StatusBus(reference.registry, reference, options)

    clock = StepClock(close_at(reference, DAY))
    store = StoreClient(bus, reference.registry)
    observer = FetchObserver(
        DayFetcher(bridge, clock, SleepRecorder(clock), RetryConfig()), RetryConfig().tries
    )
    reporter = AlertReporter(AlertPublisher(bus), clock)
    backfill = DayBackfill(observer, store, reporter.alerts, windows_for(reference), clock)
    planner = LoadPlanner(store, windows_for(reference), {TEST_SYMBOL: date(2026, 1, 1)}, clock, 1)
    watch = BridgeWatch(observer, reporter, RetryConfig().tries)
    load = InitialLoad(planner, backfill, observer, watch)
    contract = next(item for item in contracts_of(reference, 2026) if item.expiry == far)
    scope = LoadScope((contract,), DAY, timedelta(hours=15))

    assert asyncio.run(load.run(scope)) is True
    assert len(bridge.requests) >= len(missed)


def test_far_contract_that_starts_trading_while_up_is_covered_by_the_next_due(
    case: tuple[Path, Path, ReferenceData, Path],
) -> None:
    _config, market_dir, reference, path = case
    expiries = [item.expiry for item in contracts_of(reference, 2026)]
    bridge = ContractBridge(set(expiries[:2]))
    bus = StatusBus(reference.registry, reference)
    clock = StepClock(close_at(reference, DAY) - NS_PER_SECOND)
    checks = [0]

    def stop() -> bool:
        checks[0] += 1
        return bool(final_keys(bus, DAY + timedelta(days=1))) or checks[0] > MAX_CHECKS

    deps = Dependencies(
        bridge_factory=lambda _config: bridge,
        bus_factory=lambda _url, _timeout: bus,
        clock=clock,
        sleep=ArmingSleep(clock, lambda: bridge.known.add(expiries[3])),
        stop=stop,
    )
    assert run(path, market_dir, deps) == 0

    assert (TEST_SYMBOL, expiries[3]) in final_keys(bus, DAY)


def test_outage_in_the_middle_of_the_far_contracts_resumes_there(
    case: tuple[Path, Path, ReferenceData, Path],
) -> None:
    _config, _market_dir, reference, _path = case
    expiries = [item.expiry for item in contracts_of(reference, 2026) if item.last_minute.date() >= DAY]
    bridge = FailWindowBridge({item.expiry for item in contracts_of(reference, 2026)}, 7, 9)
    bus = StatusBus(reference.registry, reference)

    def stop() -> bool:
        return len(final_keys(bus, DAY)) >= len(expiries)

    run_case(case, bridge, bus, stop)

    assert len(final_keys(bus, DAY)) >= TWO_CONTRACTS
    keys = [(item.contract.symbol, item.contract.expiry, item.trade_date) for item in bus.finals]
    assert len(keys) == len(set(keys))  # no day marked twice by the resumed due


def test_final_due_day_does_not_hide_an_earlier_gap(case: tuple[Path, Path, ReferenceData, Path]) -> None:
    _config, _market_dir, reference, _path = case
    far = contracts_of(reference, 2026)[2].expiry
    gap = date(2026, 3, 31)
    bridge = ContractBridge({item.expiry for item in contracts_of(reference, 2026)})
    options = BusOptions(
        status_days={
            (TEST_SYMBOL, far): (
                status_day(DAY, DayStatus.FINAL, final=True),
                status_day(gap, DayStatus.NO_DATA),
            )
        }
    )
    bus = StatusBus(reference.registry, reference, options)
    clock = StepClock(close_at(reference, DAY))
    contract = next(item for item in contracts_of(reference, 2026) if item.expiry == far)

    assert asyncio.run(
        make_load(reference, bridge, bus, clock).run(LoadScope((contract,), DAY, UPDATE_DELAY))
    )
    assert requested(bridge, reference, gap)
    assert not requested(bridge, reference, DAY)


def test_nothing_stored_fetches_the_expiry_day_and_the_day_before(
    case: tuple[Path, Path, ReferenceData, Path],
) -> None:
    _config, _market_dir, reference, _path = case
    contract = next(item for item in contracts_of(reference, 2026) if item.expiry == "2026-04")
    expiry_day = date(2026, 4, 17)
    before = date(2026, 4, 16)
    bridge = ContractBridge({item.expiry for item in contracts_of(reference, 2026)})
    bus = StatusBus(reference.registry, reference)
    clock = StepClock(close_at(reference, expiry_day))

    assert asyncio.run(
        make_load(reference, bridge, bus, clock).run(LoadScope((contract,), expiry_day, UPDATE_DELAY))
    )
    assert requested(bridge, reference, before)
    assert requested(bridge, reference, expiry_day)


def test_far_contract_with_no_bars_costs_no_request_for_answered_days(
    case: tuple[Path, Path, ReferenceData, Path],
) -> None:
    _config, _market_dir, reference, _path = case
    far = contracts_of(reference, 2026)[2].expiry
    answered = date(2026, 3, 2)
    bridge = ContractBridge({item.expiry for item in contracts_of(reference, 2026)})
    options = BusOptions(
        status_days={(TEST_SYMBOL, far): (status_day(answered, DayStatus.FINAL, final=True),)}
    )
    bus = StatusBus(reference.registry, reference, options)
    clock = StepClock(close_at(reference, DAY))
    contract = next(item for item in contracts_of(reference, 2026) if item.expiry == far)

    assert asyncio.run(
        make_load(reference, bridge, bus, clock).run(LoadScope((contract,), DAY, UPDATE_DELAY))
    )
    assert not requested(bridge, reference, answered)
    assert requested(bridge, reference, DAY)


def test_due_run_touches_only_the_contracts_of_its_calendar_group(tmp_path: Path) -> None:
    market_dir = tmp_path / "market"
    reference = make_daily_market(market_dir)
    known: set[str] = set()
    contracts: list[Contract] = []
    for symbol in ("TSTA", "TSTB"):
        instrument = reference.registry.get(symbol)
        items = generate_contracts(instrument, ContractWindow(reference).calendar(symbol), 2026, 2026)
        known.update(item.expiry for item in items)
        contracts.extend(item for item in items if item.last_minute.date() >= DAY)
    bridge = ContractBridge(known)
    bus = StatusBus(reference.registry, reference)
    clock = StepClock(close_at(reference, DAY, "TSTA"))

    floors = {symbol: date(2026, 1, 1) for symbol in ("TSTA", "TSTB")}
    assert asyncio.run(
        make_load(reference, bridge, bus, clock, floors).run(LoadScope(tuple(contracts), DAY, UPDATE_DELAY))
    )
    assert {item[0] for item in bridge.requests} == {"TSTA", "TSTB"}
    assert all(item[1] in known for item in bridge.requests)


def test_nothing_missing_fetches_no_history(case: tuple) -> None:
    _config, _market_dir, reference, _path = case
    contract = next(item for item in contracts_of(reference, 2026) if item.expiry == "2026-04")
    bridge = ContractBridge({item.expiry for item in contracts_of(reference, 2026)})
    group = reference.registry.get(TEST_SYMBOL).calendar_group
    schedule = reference.calendar_groups[group]
    final_days = tuple(
        status_day(day, DayStatus.FINAL, final=True)
        for day in (contract.active_from.date() + timedelta(days=offset) for offset in range(400))
        if day <= DAY and expected_minutes(day, schedule)
    )
    bus = StatusBus(
        reference.registry, reference, BusOptions(status_days={(TEST_SYMBOL, contract.expiry): final_days})
    )
    clock = StepClock(close_at(reference, DAY))

    assert asyncio.run(
        make_load(reference, bridge, bus, clock).run(LoadScope((contract,), DAY, UPDATE_DELAY))
    )
    assert len(bridge.requests) <= 1  # no day with bars is asked twice
