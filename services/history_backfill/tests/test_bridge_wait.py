from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from backfill_support import TEST_EXPIRY, TEST_SYMBOL, status_day
from bridge_client import BridgeResponseError, ConnectionRejectedError
from contracts.alerts import AlertKind
from contracts.bridge import BridgeErrorCode
from contracts.reference import ReferenceData
from daily_support import (
    NS_PER_SECOND,
    BusOptions,
    DailyBus,
    SleepRecorder,
    StepClock,
    WindowFailureBridge,
    config_text,
)
from daily_support import (
    FakeBridgeClient as DailyFakeBridge,
)
from domain.bar_status import DayStatus
from domain.bars import to_ns
from domain.calendar import session_close
from history_backfill.main import Dependencies, run

DAY = date(2026, 4, 1)
UPDATE_DELAY = timedelta(hours=15)
PENDING = (date(2026, 2, 2), date(2026, 3, 2), DAY)
FEED_DISCONNECTED = "price feed is not connected"
STOP_CHECKS = 3
MAX_CONNECTS = 2
JUMP_AT_SLEEP = 4
JUMP_HOURS = 25
FIRST_WAIT = 0.5
TWO_FAILURES = 2
SECOND_ATTEMPT = 2
THIRD_ATTEMPT = 3
RESUMED_HISTORY_CALLS = 13
TWO_OUTAGES = 2


@pytest.fixture
def config_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("NT_BRIDGE_TOKEN", "test-token")
    return config_text(tmp_path / "history_backfill.toml")


class FeedDownBridge(DailyFakeBridge):
    """Connects, but history replies data_disconnected for the first calls."""

    def __init__(self, *, feed_failures: int = 0, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.feed_failures = feed_failures
        self.history_calls = 0

    async def history(self, symbol: str, expiry: str, start: int, end: int) -> Any:
        self.history_calls += 1
        if self.history_calls <= self.feed_failures:
            raise BridgeResponseError(
                self.history_calls, BridgeErrorCode.DATA_DISCONNECTED, FEED_DISCONNECTED
            )
        return await super().history(symbol, expiry, start, end)


class JumpSleep:
    """Reaches the next daily due once the outage wait follows the fetch retries."""

    def __init__(self, clock: StepClock, jump_to: int) -> None:
        self.clock = clock
        self.jump_to = jump_to
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)
        self.clock.advance(seconds)
        if len(self.calls) == JUMP_AT_SLEEP:
            self.clock.set(self.jump_to)


class BadTokenBridge(DailyFakeBridge):
    async def connect(self) -> None:
        self.connect_calls += 1
        raise ConnectionRejectedError(BridgeErrorCode.BAD_TOKEN, "invalid token")


def close_at(reference: ReferenceData, day: date = DAY) -> int:
    close = session_close(day, reference.calendar_groups["equity_index"], reference.holidays["equity_index"])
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


def logs(capsys: Any) -> list[dict[str, Any]]:
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def dependencies(
    bridge: DailyFakeBridge,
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


def pending_options() -> BusOptions:
    return BusOptions(
        status_days={(TEST_SYMBOL, TEST_EXPIRY): tuple(status_day(day, DayStatus.NO_DATA) for day in PENDING)}
    )


@dataclass(frozen=True, slots=True)
class RunCase:
    config_path: Path
    market_dir: Path
    reference: ReferenceData


@pytest.fixture
def case(config_path: Path, market_dir: Path, reference: ReferenceData) -> RunCase:
    return RunCase(config_path, market_dir, reference)


def _run(
    case: RunCase,
    bridge: DailyFakeBridge,
    bus: DailyBus,
    stop: Callable[[], bool] | None = None,
) -> tuple[int, StepClock, SleepRecorder]:
    clock = StepClock(close_at(case.reference) - NS_PER_SECOND)
    sleep = SleepRecorder(clock)
    final_stop = stop or (lambda: len(active_finals(bus)) >= 1)
    result = run(
        config_text(case.config_path, ((TEST_SYMBOL, "2026-01-01"),)),
        case.market_dir,
        dependencies(bridge, bus, clock, sleep, final_stop),
    )
    return result, clock, sleep


def test_bridge_down_at_start_is_waited_until_up(case: RunCase, capsys: Any) -> None:
    bridge = DailyFakeBridge(connect_failures=TWO_FAILURES)
    bus = DailyBus(case.reference.registry, pending_options())

    result, _clock, sleep = _run(case, bridge, bus)

    assert result == 0
    assert active_finals(bus)
    assert len(alerts(bus, AlertKind.BRIDGE_UNREACHABLE)) == 1
    assert sleep.calls[:2] == [FIRST_WAIT, 1.0]
    lines = logs(capsys)
    failures = [item for item in lines if item["event"] == "bridge_not_answering"]
    assert [item["attempt"] for item in failures] == [1, TWO_FAILURES]
    assert [item["wait_seconds"] for item in failures] == [FIRST_WAIT, 1.0]
    assert any(item["event"] == "bridge_answering" and item["attempt"] == THIRD_ATTEMPT for item in lines)


def test_price_feed_down_at_start_is_waited_until_up(case: RunCase, capsys: Any) -> None:
    bridge = FeedDownBridge(feed_failures=1)
    bus = DailyBus(case.reference.registry, pending_options())

    result, _clock, sleep = _run(case, bridge, bus)

    assert result == 0
    assert active_finals(bus)
    assert len(alerts(bus, AlertKind.BRIDGE_UNREACHABLE)) == 1
    assert sleep.calls[0] == FIRST_WAIT
    lines = logs(capsys)
    failures = [item for item in lines if item["event"] == "bridge_not_answering"]
    assert len(failures) == 1
    assert failures[0]["attempt"] == 1
    assert "data_disconnected" in failures[0]["error"]
    assert any(item["event"] == "bridge_answering" and item["attempt"] == SECOND_ATTEMPT for item in lines)


def test_lost_in_middle_of_load_waits_and_resumes(case: RunCase, capsys: Any) -> None:
    bridge = WindowFailureBridge(fail_from=2, fail_until=12)
    bus = DailyBus(case.reference.registry, pending_options())

    result, _clock, _sleep = _run(case, bridge, bus)

    assert result == 0
    assert active_finals(bus)
    assert len(alerts(bus, AlertKind.BRIDGE_UNREACHABLE)) == 1
    lines = logs(capsys)
    failures = [item for item in lines if item["event"] == "bridge_not_answering"]
    assert [item["attempt"] for item in failures] == [1, TWO_FAILURES]
    assert any(item["event"] == "bridge_answering" and item["attempt"] == THIRD_ATTEMPT for item in lines)
    assert bridge.history_calls >= RESUMED_HISTORY_CALLS


def test_two_outages_give_two_alerts(case: RunCase) -> None:
    bridge = WindowFailureBridge(fail_from=2, fail_until=12, connect_failures=1)
    bus = DailyBus(case.reference.registry, pending_options())

    result, _clock, _sleep = _run(case, bridge, bus)

    assert result == 0
    assert active_finals(bus)
    assert len(alerts(bus, AlertKind.BRIDGE_UNREACHABLE)) == TWO_OUTAGES


def test_wrong_token_stops_the_wait_and_the_next_daily_run_tries_again(case: RunCase, capsys: Any) -> None:
    bridge = BadTokenBridge()
    bus = DailyBus(case.reference.registry, pending_options())

    def stop() -> bool:
        return bridge.connect_calls >= SECOND_ATTEMPT  # one at start, one at the next daily run

    result, _clock, sleep = _run(case, bridge, bus, stop)

    assert result == 0
    assert bridge.connect_calls == SECOND_ATTEMPT
    assert sleep.calls == [1.0]  # the service slept to the daily due instead of exiting
    assert len(alerts(bus, AlertKind.BRIDGE_UNREACHABLE)) == TWO_OUTAGES  # one alert per attempt
    lines = logs(capsys)
    assert not any(item["event"] == "bridge_not_answering" for item in lines)


def test_daily_outage_waits_past_the_next_daily_time_and_runs_both_dues(case: RunCase, capsys: Any) -> None:
    bridge = WindowFailureBridge(fail_from=2, fail_until=12)
    bus = DailyBus(case.reference.registry)
    clock = StepClock(close_at(case.reference) - NS_PER_SECOND)
    next_due = close_at(case.reference, DAY + timedelta(days=1)) + NS_PER_SECOND
    sleep = JumpSleep(clock, next_due)
    path = config_text(case.config_path, ((TEST_SYMBOL, "2026-01-01"),))

    result = run(
        path,
        case.market_dir,
        Dependencies(
            bridge_factory=lambda _config: bridge,
            bus_factory=lambda _url, _timeout: bus,
            clock=clock,
            sleep=sleep,
            stop=lambda: any(item.trade_date == (DAY + timedelta(days=1)).isoformat() for item in bus.finals),
        ),
    )

    assert result == 0
    dates = [item.trade_date for item in bus.finals]
    assert set(dates) == {DAY.isoformat(), (DAY + timedelta(days=1)).isoformat()}
    first_next_day = dates.index((DAY + timedelta(days=1)).isoformat())
    assert all(day == DAY.isoformat() for day in dates[:first_next_day])
    assert len(alerts(bus, AlertKind.BRIDGE_UNREACHABLE)) == 1
    assert any(item["event"] == "bridge_answering" for item in logs(capsys))


def test_stop_ends_the_wait(case: RunCase) -> None:
    bridge = DailyFakeBridge(connect_failures=1000)
    bus = DailyBus(case.reference.registry, pending_options())
    checks = [0]

    def stop() -> bool:
        checks[0] += 1
        return checks[0] > STOP_CHECKS

    result, _clock, _sleep = _run(case, bridge, bus, stop)

    assert result == 0
    assert MAX_CONNECTS >= bridge.connect_calls >= 1
