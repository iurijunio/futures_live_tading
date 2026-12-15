from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from backfill_support import TEST_EXPIRY, TEST_SYMBOL, status_day
from contracts.alerts import AlertKind
from contracts.reference import ReferenceData
from daily_support import (
    NS_PER_SECOND,
    BusOptions,
    DailyBus,
    FakeBridgeClient,
    SleepRecorder,
    StepClock,
    config_text,
)
from domain.bar_status import DayStatus
from domain.bars import to_ns
from domain.calendar import session_close
from history_backfill.main import Dependencies, run
from nats.errors import ConnectionClosedError, NoRespondersError

DAY = date(2026, 4, 1)
UPDATE_DELAY = timedelta(hours=15)
START_MARGIN = 10 * NS_PER_SECOND
ANSWER_ATTEMPT = 3
MID_LOAD_REQUESTS = 4
RECONNECT_CALLS = 2
MAX_RECONNECT_WAIT_CHECKS = 8
DAILY_RUN_CHECKS = 3  # store wait, bridge wait, then the service loop check before the daily run


class RequestErrorBus(DailyBus):
    """Raises the scripted real exception on the given 1-based request numbers."""

    def __init__(
        self,
        registry: Any,
        options: BusOptions,
        errors: dict[int, Callable[[], BaseException]],
    ) -> None:
        super().__init__(registry, options)
        self.errors = errors
        self.requests = 0

    async def request(self, subject: str, payload: bytes) -> bytes:
        self.requests += 1
        factory = self.errors.get(self.requests)
        if factory is not None:
            raise factory()
        return await super().request(subject, payload)


class ClosingClientBus(DailyBus):
    """Emulates a NATS client that closes once during the startup wait."""

    def __init__(self, registry: Any, options: BusOptions) -> None:
        super().__init__(registry, options)
        self.client_open = False
        self.closed_once = False

    async def connect(self) -> None:
        self.connect_calls += 1
        self.client_open = True

    async def request(self, subject: str, payload: bytes) -> bytes:
        if not self.client_open:
            raise ConnectionClosedError("nats: connection closed")
        if not self.closed_once:
            self.closed_once = True
            self.client_open = False
            raise ConnectionClosedError("nats: connection closed")
        return await super().request(subject, payload)


class ArmAtDueBridge(FakeBridgeClient):
    """Arms a store drop once the daily due has arrived, before its history call."""

    def __init__(self, clock: StepClock, due: int, arm: Callable[[], None]) -> None:
        super().__init__()
        self.clock = clock
        self.due = due
        self.arm = arm
        self.armed = False

    async def history(self, symbol: str, expiry: str, start: int, end: int) -> Any:
        if self.clock() >= self.due and not self.armed:
            self.armed = True
            self.arm()
        return await super().history(symbol, expiry, start, end)


class DropOnceBus(DailyBus):
    """Fails the next request once after `arm()`, like a NATS request timing out."""

    def __init__(self, registry: Any, options: BusOptions) -> None:
        super().__init__(registry, options)
        self.armed = False
        self.dropped = False

    def arm(self) -> None:
        self.armed = True

    async def request(self, subject: str, payload: bytes) -> bytes:
        if self.armed and not self.dropped:
            self.dropped = True
            raise TimeoutError("nats request timed out")
        return await super().request(subject, payload)


class ValueErrorAtDueBridge(FakeBridgeClient):
    """Raises a programming error from history once the daily due time has passed."""

    def __init__(self, clock: StepClock, due: int) -> None:
        super().__init__()
        self.clock = clock
        self.due = due

    async def history(self, symbol: str, expiry: str, start: int, end: int) -> Any:
        if self.clock() >= self.due:
            raise ValueError("bug in daily")
        return await super().history(symbol, expiry, start, end)


class ConnectErrorBus(DailyBus):
    """Raises a real connection error on the first `failures` connect attempts."""

    def __init__(
        self,
        registry: Any,
        options: BusOptions,
        error: BaseException,
        failures: int,
    ) -> None:
        super().__init__(registry, options)
        self.error = error
        self.connect_failures = failures

    async def connect(self) -> None:
        self.connect_calls += 1
        if self.connect_calls <= self.connect_failures:
            raise self.error


@pytest.fixture
def config_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("NT_BRIDGE_TOKEN", "test-token")
    return config_text(tmp_path / "history_backfill.toml")


def close_at(reference: ReferenceData) -> int:
    close = session_close(DAY, reference.calendar_groups["equity_index"], reference.holidays["equity_index"])
    assert close is not None
    return to_ns(close + UPDATE_DELAY)


def active_finals(bus: DailyBus) -> list[Any]:
    return [
        item
        for item in bus.finals
        if item.contract.expiry == TEST_EXPIRY and item.trade_date == DAY.isoformat()
    ]


def alerts(bus: DailyBus, kind: AlertKind) -> list[Any]:
    return [item for item in bus.published if item[1].kind is kind]


def logs(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def dependencies(
    bridge: FakeBridgeClient,
    bus: DailyBus,
    clock: StepClock,
    sleep: SleepRecorder,
    stop: Callable[[], bool],
) -> Dependencies:
    return Dependencies(
        bridge_factory=lambda _config: bridge,
        bus_factory=lambda _url, _timeout: bus,
        clock=clock,
        sleep=sleep,
        stop=stop,
    )


def options_with_pending_day() -> BusOptions:
    return BusOptions(status_days={(TEST_SYMBOL, TEST_EXPIRY): (status_day(DAY, DayStatus.NO_DATA),)})


def timeout_error() -> TimeoutError:
    return TimeoutError("nats request timed out")


def value_error() -> ValueError:
    return ValueError("bug in load")


@pytest.mark.parametrize(
    "error_factory",
    [
        pytest.param(
            lambda: NoRespondersError("nats: no responders available for request"), id="no_responders"
        ),
        pytest.param(lambda: TimeoutError("nats request timed out"), id="timeout"),
    ],
)
def test_store_not_answering_at_start_waits_then_loads(
    config_path: Path,
    market_dir: Path,
    reference: ReferenceData,
    capsys: pytest.CaptureFixture[str],
    error_factory: Callable[[], BaseException],
) -> None:
    path = config_text(config_path, ((TEST_SYMBOL, "2026-01-01"),))
    clock = StepClock(close_at(reference) - START_MARGIN)
    sleep = SleepRecorder(clock)
    bridge = FakeBridgeClient()
    bus = RequestErrorBus(
        reference.registry,
        options_with_pending_day(),
        {1: error_factory, 2: error_factory},
    )

    result = run(
        path,
        market_dir,
        dependencies(bridge, bus, clock, sleep, lambda: len(active_finals(bus)) >= 1),
    )

    assert result == 0
    assert sleep.calls[:2] == pytest.approx([0.5, 1.0], abs=0.01)
    assert active_finals(bus)
    assert len(alerts(bus, AlertKind.STORE_UNREACHABLE)) == 1
    lines = logs(capsys)
    waits = [item for item in lines if item["event"] == "store_not_answering"]
    assert [item["attempt"] for item in waits] == [1, 2]
    assert [item["wait_seconds"] for item in waits] == [0.5, 1.0]
    assert any(item["event"] == "store_answering" and item["attempt"] == ANSWER_ATTEMPT for item in lines)


def test_connection_refused_at_start_is_waited_out_then_loads(
    config_path: Path,
    market_dir: Path,
    reference: ReferenceData,
) -> None:
    path = config_text(config_path, ((TEST_SYMBOL, "2026-01-01"),))
    clock = StepClock(close_at(reference) - START_MARGIN)
    sleep = SleepRecorder(clock)
    bridge = FakeBridgeClient()
    bus = ConnectErrorBus(
        reference.registry,
        options_with_pending_day(),
        ConnectionRefusedError("connection refused"),
        failures=2,
    )

    result = run(
        path,
        market_dir,
        dependencies(bridge, bus, clock, sleep, lambda: len(active_finals(bus)) >= 1),
    )

    assert result == 0
    assert sleep.calls[:2] == pytest.approx([0.5, 1.0], abs=0.01)
    assert active_finals(bus)
    assert len(alerts(bus, AlertKind.STORE_UNREACHABLE)) == 1


def test_client_closed_during_startup_wait_reconnects_then_loads(
    config_path: Path,
    market_dir: Path,
    reference: ReferenceData,
) -> None:
    path = config_text(config_path, ((TEST_SYMBOL, "2026-01-01"),))
    clock = StepClock(close_at(reference) - START_MARGIN)
    sleep = SleepRecorder(clock)
    bridge = FakeBridgeClient()
    bus = ClosingClientBus(reference.registry, options_with_pending_day())
    stop_checks = [0]

    def stop() -> bool:
        stop_checks[0] += 1
        return len(active_finals(bus)) >= 1 or stop_checks[0] > MAX_RECONNECT_WAIT_CHECKS

    result = run(path, market_dir, dependencies(bridge, bus, clock, sleep, stop))

    assert result == 0
    assert bus.connect_calls >= RECONNECT_CALLS
    assert sleep.calls[0] == pytest.approx(0.5)
    assert active_finals(bus)


def test_value_error_mid_load_is_logged_not_reported_and_service_keeps_running(
    config_path: Path,
    market_dir: Path,
    reference: ReferenceData,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = config_text(config_path, ((TEST_SYMBOL, "2026-01-01"),))
    clock = StepClock(close_at(reference) - NS_PER_SECOND)
    sleep = SleepRecorder(clock)
    bridge = FakeBridgeClient()
    bus = RequestErrorBus(reference.registry, options_with_pending_day(), {2: value_error})

    result = run(
        path,
        market_dir,
        dependencies(bridge, bus, clock, sleep, lambda: len(active_finals(bus)) >= 1),
    )

    assert result == 0
    assert alerts(bus, AlertKind.STORE_UNREACHABLE) == []
    assert active_finals(bus)
    lines = logs(capsys)
    unexpected = [item for item in lines if item["event"] == "unexpected_error"]
    assert len(unexpected) == 1
    assert unexpected[0]["where"] == "initial_load"
    assert "Traceback (most recent call last)" in unexpected[0]["traceback"]
    assert "ValueError: bug in load" in unexpected[0]["traceback"]


def test_value_error_in_daily_update_is_logged_not_reported_and_service_keeps_running(
    config_path: Path,
    market_dir: Path,
    reference: ReferenceData,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = config_text(config_path, ((TEST_SYMBOL, "2026-01-01"),))
    due = close_at(reference) - NS_PER_SECOND
    clock = StepClock(due)
    sleep = SleepRecorder(clock)
    bridge = ValueErrorAtDueBridge(clock, due + NS_PER_SECOND)
    bus = DailyBus(reference.registry, options_with_pending_day())
    stop_checks = [0]

    def stop() -> bool:
        stop_checks[0] += 1
        return stop_checks[0] > DAILY_RUN_CHECKS

    result = run(path, market_dir, dependencies(bridge, bus, clock, sleep, stop))

    assert result == 0
    assert alerts(bus, AlertKind.STORE_UNREACHABLE) == []
    lines = logs(capsys)
    unexpected = [item for item in lines if item["event"] == "unexpected_error"]
    assert len(unexpected) == 1
    assert unexpected[0]["where"] in ("initial_load", "daily_run")
    assert "Traceback (most recent call last)" in unexpected[0]["traceback"]
    assert "ValueError: bug in daily" in unexpected[0]["traceback"]


def test_store_drop_during_a_daily_run_waits_then_reruns_the_same_due(
    config_path: Path,
    market_dir: Path,
    reference: ReferenceData,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = config_text(config_path, ((TEST_SYMBOL, "2099-01-01"),))
    due = close_at(reference)
    clock = StepClock(due - NS_PER_SECOND)
    sleep = SleepRecorder(clock)
    bus = DropOnceBus(reference.registry, BusOptions())
    bridge = ArmAtDueBridge(clock, due, bus.arm)

    result = run(
        path,
        market_dir,
        dependencies(bridge, bus, clock, sleep, lambda: len(active_finals(bus)) >= 1),
    )

    assert result == 0
    assert active_finals(bus)
    assert len(alerts(bus, AlertKind.STORE_UNREACHABLE)) == 1
    assert any(item["event"] == "store_answering" for item in logs(capsys))


def test_store_failing_mid_load_alerts_once_and_the_service_keeps_running(
    config_path: Path,
    market_dir: Path,
    reference: ReferenceData,
) -> None:
    path = config_text(config_path, ((TEST_SYMBOL, "2026-01-01"),))
    clock = StepClock(close_at(reference) - NS_PER_SECOND)
    sleep = SleepRecorder(clock)
    bridge = FakeBridgeClient()
    bus = RequestErrorBus(
        reference.registry, options_with_pending_day(), {2: timeout_error, 3: timeout_error}
    )

    result = run(
        path,
        market_dir,
        dependencies(bridge, bus, clock, sleep, lambda: len(active_finals(bus)) >= 1),
    )

    assert result == 0
    assert len(alerts(bus, AlertKind.STORE_UNREACHABLE)) == 1
    assert bus.requests >= MID_LOAD_REQUESTS
    assert [item.trade_date for item in active_finals(bus)] == [DAY.isoformat()]
