from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from backfill_support import TEST_EXPIRY, TEST_SYMBOL, make_market, reference_from, status_day
from bridge_client import BridgeClientError
from contracts.alerts import AlertKind
from contracts.bar_store import (
    SCHEMA_VERSION,
    StatusReport,
    StoreError,
    StoreErrorCode,
    decode_message,
    encode_message,
)
from contracts.reference import ReferenceData
from daily_support import BusOptions, DailyBus, FakeBridgeClient, SleepRecorder, StepClock, config_text
from domain.bar_status import DayStatus
from domain.bars import NS_PER_MINUTE, to_ns
from domain.calendar import session_close
from history_backfill.main import Dependencies, run

DAY = date(2026, 4, 1)
UPDATE_DELAY = timedelta(hours=15)
PENDING = (date(2026, 1, 5), date(2026, 2, 2), date(2026, 3, 2), DAY)
FUTURE_FLOORS = ((TEST_SYMBOL, "2099-01-01"),)
LOAD_FLOORS = ((TEST_SYMBOL, "2026-01-01"),)
NS_PER_SECOND = 1_000_000_000
JUMP_HOURS = 25
MAX_CHECKS = 12
TWO_STALLS = 2
TWO_DAYS = 2
WIDE_AFTER_TWO_STALLS = 19
MAX_LOAD_WIDE = 24
NEXT_DAY_WIDE = 7
MAX_DAILY_WIDE = 16
MAX_FINAL_WIDE = 18


class ScriptedWideBridge(FakeBridgeClient):
    """Answers the one-minute readiness probe but fails the listed wide workload requests."""

    def __init__(self, fail: frozenset[int], **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self.fail = fail
        self.wide = 0

    async def history(self, symbol: str, expiry: str, start: int, end: int) -> Any:
        if end - start > NS_PER_MINUTE:
            self.wide += 1
            if self.wide in self.fail:
                raise BridgeClientError("wide history keeps failing")
        return await super().history(symbol, expiry, start, end)


class ArmAtDueBridge(ScriptedWideBridge):
    def __init__(self, clock: StepClock, due: int, arm: Callable[[], None]) -> None:
        super().__init__(frozenset())
        self.clock = clock
        self.due = due
        self.arm = arm
        self.armed = False

    async def history(self, symbol: str, expiry: str, start: int, end: int) -> Any:
        if self.clock() >= self.due and not self.armed:
            self.armed = True
            self.arm()
        return await super().history(symbol, expiry, start, end)


class JumpSleep:
    def __init__(self, clock: StepClock, jump_at: int) -> None:
        self.clock = clock
        self.jump_at = jump_at
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)
        self.clock.advance(seconds)
        if len(self.calls) == self.jump_at:
            self.clock.advance(JUMP_HOURS * 3600)


class StoreErrorBus(DailyBus):
    """Returns a typed store error for status requests once armed."""

    def __init__(self, registry: Any, options: Any = None) -> None:
        super().__init__(registry, options)
        self.armed = False

    def arm(self) -> None:
        self.armed = True

    async def request(self, subject: str, payload: bytes) -> bytes:
        message = decode_message(payload, self.registry)
        if self.armed and isinstance(message, StatusReport):
            error = StoreError(SCHEMA_VERSION, StoreErrorCode.STORAGE_FAILURE, "disk full")
            return encode_message(error, self.registry)
        return await super().request(subject, payload)


@pytest.fixture
def case(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, ReferenceData]:
    monkeypatch.setenv("NT_BRIDGE_TOKEN", "test-token")
    config = config_text(tmp_path / "history_backfill.toml")
    market_dir = tmp_path / "market"
    return config, market_dir, reference_from(make_market(market_dir, months=(4, 7)))


def close_at(reference: ReferenceData, day: date = DAY) -> int:
    close = session_close(day, reference.calendar_groups["equity_index"], reference.holidays["equity_index"])
    assert close is not None
    return to_ns(close + UPDATE_DELAY)


def options_with_days(days: tuple[date, ...]) -> BusOptions:
    statuses = tuple(status_day(day, DayStatus.NO_DATA) for day in days)
    return BusOptions(status_days={(TEST_SYMBOL, TEST_EXPIRY): statuses})


def active_finals(bus: DailyBus, day: date = DAY) -> list[Any]:
    return [item for item in bus.finals if item.trade_date == day.isoformat()]


def alerts(bus: DailyBus, kind: AlertKind) -> list[Any]:
    return [item for item in bus.published if item[1].kind is kind]


def dependencies(
    bridge: FakeBridgeClient,
    bus: DailyBus,
    clock: StepClock,
    sleep: Any,
    stop: Callable[[], bool],
) -> Dependencies:
    return Dependencies(
        bridge_factory=lambda _config: bridge,
        bus_factory=lambda _url, _timeout: bus,
        clock=clock,
        sleep=sleep,
        stop=stop,
    )


def checking_stop(limit: int = MAX_CHECKS) -> Callable[[], bool]:
    checks = [0]

    def stop() -> bool:
        checks[0] += 1
        return checks[0] > limit

    return stop


def test_load_range_that_always_fails_ends_with_one_alert_and_the_daily_run_goes_on(
    case: tuple[Path, Path, ReferenceData],
) -> None:
    config_path, market_dir, reference = case
    clock = StepClock(close_at(reference) - 10 * NS_PER_SECOND)
    sleep = SleepRecorder(clock)
    bridge = ScriptedWideBridge(frozenset(range(1, 19)))  # three failed ranges, then the resume
    bus = DailyBus(reference.registry, options_with_days(PENDING[:3]))
    path = config_text(config_path, LOAD_FLOORS)

    result = run(
        path,
        market_dir,
        dependencies(bridge, bus, clock, sleep, lambda: bool(active_finals(bus))),
    )

    assert result == 0
    signals = alerts(bus, AlertKind.BRIDGE_UNREACHABLE)
    assert len(signals) == 1
    assert signals[0][1].trade_date is not None
    assert bridge.wide >= WIDE_AFTER_TWO_STALLS  # the next daily run fetched again
    assert active_finals(bus)


def test_load_resumes_again_after_a_failure_with_progress(case: tuple[Path, Path, ReferenceData]) -> None:
    config_path, market_dir, reference = case
    clock = StepClock(close_at(reference) - NS_PER_SECOND)
    sleep = SleepRecorder(clock)
    # First stall before any day is stored; after progress, a second stall on a later day.
    bridge = ScriptedWideBridge(frozenset(range(1, 10)) | frozenset(range(11, 20)))
    bus = DailyBus(reference.registry, options_with_days(PENDING))
    path = config_text(config_path, LOAD_FLOORS)

    result = run(
        path,
        market_dir,
        dependencies(bridge, bus, clock, sleep, lambda: len(bus.finals) >= len(PENDING)),
    )

    assert result == 0
    signals = alerts(bus, AlertKind.BRIDGE_UNREACHABLE)
    assert len(signals) == TWO_STALLS
    dates = {item[1].trade_date for item in signals}
    assert len(dates) == TWO_STALLS
    assert dates <= {day.isoformat() for day in PENDING}

    assert len(bus.finals) >= len(PENDING)
    assert bridge.wide <= MAX_LOAD_WIDE  # no unbounded retry of the failed days


def test_daily_range_that_always_fails_ends_with_one_alert_and_the_next_due_runs(
    case: tuple[Path, Path, ReferenceData],
) -> None:
    config_path, market_dir, reference = case
    clock = StepClock(close_at(reference) - NS_PER_SECOND)
    bridge = ScriptedWideBridge(frozenset(range(1, 13)))
    bus = DailyBus(reference.registry)
    path = config_text(config_path, FUTURE_FLOORS)
    next_day = DAY + timedelta(days=1)

    result = run(
        path,
        market_dir,
        dependencies(
            bridge,
            bus,
            clock,
            JumpSleep(clock, 4),
            lambda: bool(active_finals(bus, next_day)),
        ),
    )

    assert result == 0
    signals = alerts(bus, AlertKind.BRIDGE_UNREACHABLE)
    assert len(signals) == 1
    assert signals[0][1].trade_date == DAY.isoformat()
    assert bridge.wide >= NEXT_DAY_WIDE
    assert active_finals(bus, next_day)


def test_daily_run_resumes_after_a_failure_with_progress(case: tuple[Path, Path, ReferenceData]) -> None:
    config_path, market_dir, reference = case
    earlier = date(2026, 3, 2)
    clock = StepClock(close_at(reference) - NS_PER_SECOND)
    sleep = SleepRecorder(clock)
    bridge = ScriptedWideBridge(frozenset({1, 2, 3, 5, 6, 7}))
    bus = DailyBus(
        reference.registry,
        BusOptions(status_days={(TEST_SYMBOL, TEST_EXPIRY): (status_day(earlier, DayStatus.PARTIAL),)}),
    )
    path = config_text(config_path, FUTURE_FLOORS)

    result = run(
        path,
        market_dir,
        dependencies(
            bridge, bus, clock, sleep, lambda: any(item.trade_date == DAY.isoformat() for item in bus.finals)
        ),
    )

    assert result == 0
    day_keys = [(item.contract.symbol, item.contract.expiry, item.trade_date) for item in bus.finals]
    assert len(day_keys) >= TWO_DAYS and len(set(day_keys)) == len(day_keys)
    assert any(item.trade_date == DAY.isoformat() for item in bus.finals)
    assert bridge.wide <= MAX_DAILY_WIDE


def test_typed_store_error_in_the_load_is_reported_without_waiting(
    case: tuple[Path, Path, ReferenceData], capsys: Any
) -> None:
    config_path, market_dir, reference = case
    clock = StepClock(close_at(reference) - NS_PER_SECOND)
    sleep = SleepRecorder(clock)
    bridge = ScriptedWideBridge(frozenset())
    bus = StoreErrorBus(reference.registry, options_with_days(PENDING[:1]))
    bus.armed = True
    path = config_text(config_path, LOAD_FLOORS)

    result = run(path, market_dir, dependencies(bridge, bus, clock, sleep, checking_stop(8)))

    assert result == 0
    assert alerts(bus, AlertKind.STORE_ERROR)
    assert alerts(bus, AlertKind.STORE_UNREACHABLE) == []
    lines = [json.loads(item)["event"] for item in capsys.readouterr().out.splitlines()]
    assert "store_not_answering" not in lines


def test_typed_store_error_in_the_daily_run_is_reported_without_waiting(
    case: tuple[Path, Path, ReferenceData], capsys: Any
) -> None:
    config_path, market_dir, reference = case
    due = close_at(reference)
    clock = StepClock(due - NS_PER_SECOND)
    sleep = SleepRecorder(clock)
    bus = StoreErrorBus(reference.registry)
    path = config_text(config_path, FUTURE_FLOORS)

    result = run(
        path,
        market_dir,
        dependencies(
            ArmAtDueBridge(clock, due, bus.arm),
            bus,
            clock,
            sleep,
            checking_stop(8),
        ),
    )

    assert result == 0
    assert alerts(bus, AlertKind.STORE_ERROR)
    assert alerts(bus, AlertKind.STORE_UNREACHABLE) == []
    lines = [json.loads(item)["event"] for item in capsys.readouterr().out.splitlines()]
    assert "store_not_answering" not in lines


def test_retry_reruns_only_the_failed_contract_and_marks_each_day_once(
    case: tuple[Path, Path, ReferenceData],
) -> None:
    config_path, market_dir, reference = case
    clock = StepClock(close_at(reference) - NS_PER_SECOND)
    sleep = SleepRecorder(clock)
    bridge = ScriptedWideBridge(frozenset(range(2, 11)))
    bus = DailyBus(reference.registry)
    path = config_text(config_path, FUTURE_FLOORS)

    result = run(
        path,
        market_dir,
        dependencies(bridge, bus, clock, sleep, lambda: len(bus.finals) >= TWO_DAYS),
    )

    assert result == 0
    keys = [(item.contract.symbol, item.contract.expiry, item.trade_date) for item in bus.finals]
    assert len(keys) >= TWO_DAYS
    assert len(set(keys)) == len(keys)
    assert len(alerts(bus, AlertKind.BRIDGE_UNREACHABLE)) == 1
    assert bridge.wide <= MAX_FINAL_WIDE
