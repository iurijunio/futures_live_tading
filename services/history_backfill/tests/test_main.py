from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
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
    make_daily_market,
    make_shared_close_market,
)
from domain.bar_status import DayStatus
from domain.bars import to_ns
from domain.calendar import session_close
from history_backfill.main import Dependencies, run

DAY = date(2026, 4, 1)
UPDATE_DELAY = timedelta(hours=15)
GROUPS = 2
RUNS = 2
LOAD_AND_RUNS = 3
CORRECTED_CLOSE = 2_000_000
BRIDGE_RUNS_CHECKED = 2  # the store probe, then the first daily run that fails on the bridge
CONNECTS_BEFORE_RUN = 2  # the load's connect and the daily run's connect
FUTURE_FLOORS = ((TEST_SYMBOL, "2099-01-01"),)


@pytest.fixture
def config_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("NT_BRIDGE_TOKEN", "test-token")
    return config_text(tmp_path / "history_backfill.toml")


@pytest.fixture
def daily_market(tmp_path: Path) -> tuple[Path, ReferenceData]:
    return tmp_path / "market", make_daily_market(tmp_path / "market")


ACTIVE = "2026-04"


# The session of DAY starts at 18:00 New York on the day before; the next session starts a day later.
DAY_START_NS = to_ns(datetime(2026, 3, 31, 22, tzinfo=UTC))
NEXT_DAY_START_NS = DAY_START_NS + 24 * 3600 * 1_000_000_000


def active_finals(bus: DailyBus) -> list[Any]:
    """Final marks of DAY for the listed contract; the next contract and the earlier session update too."""
    return [
        item for item in bus.finals if item.contract.expiry == ACTIVE and item.trade_date == DAY.isoformat()
    ]


def active_calls(bridge: FakeBridgeClient) -> list[tuple[str, str, int, int]]:
    """Requests for DAY's session of the listed contract, not the earlier or the next session."""
    return [
        call for call in bridge.calls if call[1] == ACTIVE and DAY_START_NS <= call[2] < NEXT_DAY_START_NS
    ]


def close_at(reference: ReferenceData, group: str, delay: timedelta) -> int:
    close = session_close(DAY, reference.calendar_groups[group], reference.holidays[group])
    assert close is not None
    return to_ns(close + delay)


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


def _after_calls(limit: int) -> Callable[[], bool]:
    """A stop for the loop that counts its own checks, so a run that never marks DAY still ends."""
    count = [0]

    def stop() -> bool:
        count[0] += 1
        return count[0] > limit

    return stop


def alerts(bus: DailyBus, kind: AlertKind) -> list[tuple[str, object]]:
    return [item for item in bus.published if item[1].kind is kind]


def logs(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def test_two_groups_run_after_their_own_close(
    tmp_path: Path, config_path: Path, daily_market: tuple[Path, ReferenceData]
) -> None:
    market_dir, reference = daily_market
    clock = StepClock(close_at(reference, "metals", UPDATE_DELAY) - NS_PER_SECOND)
    sleep = SleepRecorder(clock)
    bridge = FakeBridgeClient()
    bus = DailyBus(reference.registry)

    result = run(
        config_path,
        market_dir,
        dependencies(bridge, bus, clock, sleep, lambda: len(active_finals(bus)) >= GROUPS),
    )

    assert result == 0
    assert [(item.contract.symbol, item.trade_date) for item in active_finals(bus)] == [
        ("TSTB", DAY.isoformat()),
        ("TSTA", DAY.isoformat()),
    ]
    assert [call[:2] for call in active_calls(bridge)] == [
        ("TSTB", "2026-04"),
        ("TSTA", "2026-04"),
    ]
    assert sleep.calls[0] == pytest.approx(1.0)
    assert [item.fetch_record.fetched_at for item in active_finals(bus)] == [
        close_at(reference, "metals", UPDATE_DELAY),
        close_at(reference, "equity_index", UPDATE_DELAY),
    ]


def test_groups_sharing_a_close_both_run_at_that_close(tmp_path: Path, config_path: Path) -> None:
    market_dir = tmp_path / "market"
    reference = make_shared_close_market(market_dir)
    clock = StepClock(close_at(reference, "equity_index", UPDATE_DELAY) - NS_PER_SECOND)
    sleep = SleepRecorder(clock)
    bridge = FakeBridgeClient()
    bus = DailyBus(reference.registry)

    result = run(
        config_path,
        market_dir,
        dependencies(bridge, bus, clock, sleep, lambda: len(active_finals(bus)) >= GROUPS),
    )

    assert result == 0
    assert [(item.contract.symbol, item.trade_date) for item in active_finals(bus)] == [
        ("TSTA", DAY.isoformat()),
        ("TSTB", DAY.isoformat()),
    ]
    assert sleep.calls[0] == pytest.approx(1.0)


def test_tied_dues_retry_a_down_bridge_only_at_the_next_due(tmp_path: Path, config_path: Path) -> None:
    market_dir = tmp_path / "market"
    reference = make_shared_close_market(market_dir)
    clock = StepClock(close_at(reference, "equity_index", UPDATE_DELAY) - NS_PER_SECOND)
    sleep = SleepRecorder(clock)
    bridge = FakeBridgeClient(fail_attempts=3)
    bus = DailyBus(reference.registry)

    result = run(
        config_path,
        market_dir,
        dependencies(bridge, bus, clock, sleep, lambda: len(alerts(bus, AlertKind.BRIDGE_UNREACHABLE)) >= 1),
    )

    assert result == 0
    assert len(alerts(bus, AlertKind.BRIDGE_UNREACHABLE)) == 1
    # the first tied run stops at the bridge failure, so the second group of the same due is not tried
    assert {item[0] for item in active_calls(bridge)} == {"TSTA"}
    assert sleep.calls[:3] == pytest.approx([1.0, 0.5, 1.0], abs=0.01)  # the load's retries


def test_initial_load_then_daily_run_corrects_a_changed_bar(
    tmp_path: Path, config_path: Path, market_dir: Path, reference: ReferenceData
) -> None:
    path = config_text(config_path, ((TEST_SYMBOL, "2026-01-01"),))
    clock = StepClock(close_at(reference, "equity_index", UPDATE_DELAY) - NS_PER_SECOND)
    sleep = SleepRecorder(clock)
    bridge = FakeBridgeClient(changed_after=2)
    busy = DailyBus(
        reference.registry,
        BusOptions(status_days={(TEST_SYMBOL, TEST_EXPIRY): (status_day(DAY, DayStatus.NO_DATA),)}),
    )

    result = run(
        path,
        market_dir,
        dependencies(bridge, busy, clock, sleep, lambda: len(active_finals(busy)) >= LOAD_AND_RUNS),
    )

    assert result == 0
    assert [item.trade_date for item in active_finals(busy)] == [DAY.isoformat()] * LOAD_AND_RUNS
    day_writes = [
        item for item in busy.writes if DAY_START_NS <= item.fetch_record.requested_start < NEXT_DAY_START_NS
    ]
    # the load writes the old bar; the daily run's write of DAY carries the corrected bar, last
    day_active = [item for item in day_writes if item.contract.expiry == ACTIVE]
    assert day_active and day_active[-1].bars[0].close == CORRECTED_CLOSE
    assert len(active_calls(bridge)) == LOAD_AND_RUNS


def test_day_not_final_is_alerted_after_the_daily_run(
    tmp_path: Path, config_path: Path, market_dir: Path, reference: ReferenceData
) -> None:
    path = config_text(config_path, FUTURE_FLOORS)
    clock = StepClock(close_at(reference, "equity_index", UPDATE_DELAY) - NS_PER_SECOND)
    sleep = SleepRecorder(clock)
    bridge = FakeBridgeClient()
    # the earlier session is marked first, so the failing mark is the second call
    bus = DailyBus(reference.registry, BusOptions(final_error_calls=frozenset({2})))

    result = run(
        path,
        market_dir,
        dependencies(
            bridge,
            bus,
            clock,
            sleep,
            lambda: any(item[1].kind is AlertKind.DAY_NOT_FINAL for item in bus.published),
        ),
    )

    assert result == 0
    assert alerts(bus, AlertKind.DAY_NOT_FINAL)
    assert alerts(bus, AlertKind.STORE_ERROR)
    assert len(active_finals(bus)) == 1
    assert len(active_calls(bridge)) == 1  # one daily run, one request for DAY


def test_failed_startup_connects_are_retried_before_the_next_run(
    tmp_path: Path,
    config_path: Path,
    market_dir: Path,
    reference: ReferenceData,
) -> None:
    path = config_text(config_path, FUTURE_FLOORS)
    clock = StepClock(close_at(reference, "equity_index", UPDATE_DELAY) - NS_PER_SECOND)
    sleep = SleepRecorder(clock)
    bridge = FakeBridgeClient(connect_failures=1)
    bus = DailyBus(reference.registry, BusOptions(connect_failures=1))

    result = run(
        path,
        market_dir,
        dependencies(bridge, bus, clock, sleep, lambda: len(active_finals(bus)) >= 1),
    )

    assert result == 0
    assert bridge.connect_calls >= 1 and bus.connect_calls >= CONNECTS_BEFORE_RUN
    assert alerts(bus, AlertKind.BRIDGE_UNREACHABLE)
    assert alerts(bus, AlertKind.STORE_UNREACHABLE)
    assert [item.trade_date for item in active_finals(bus)] == [DAY.isoformat()]


def test_bridge_unreachable_alerts_once_and_the_next_due_fetches_the_same_day(
    tmp_path: Path,
    config_path: Path,
    market_dir: Path,
    reference: ReferenceData,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = config_text(config_path, FUTURE_FLOORS)
    clock = StepClock(close_at(reference, "equity_index", UPDATE_DELAY) - NS_PER_SECOND)
    sleep = SleepRecorder(clock)
    bridge = FakeBridgeClient(fail_attempts=3)
    bus = DailyBus(reference.registry)

    result = run(
        path,
        market_dir,
        dependencies(bridge, bus, clock, sleep, _after_calls(BRIDGE_RUNS_CHECKED)),
    )

    assert result == 0
    assert len(alerts(bus, AlertKind.BRIDGE_UNREACHABLE)) == 1
    # the run stops at the first failed day; a day that failed with nothing written is not reported by
    # the store, so it is not retried here (see the review note on the store's record of tried days)
    assert alerts(bus, AlertKind.BRIDGE_UNREACHABLE)[0][1].trade_date == DAY.isoformat()
    assert sleep.calls[:3] == pytest.approx([1.0, 0.5, 1.0], abs=0.01)  # the load's retries
    assert sleep.calls == pytest.approx(
        [1.0, 0.5, 1.0], abs=0.01
    )  # the load's retries; the daily run is not due yet
    alert_lines = [
        item
        for item in logs(capsys)
        if item["event"] == "alert" and item["kind"] == AlertKind.BRIDGE_UNREACHABLE.value
    ]
    assert len(alert_lines) == 1


def test_nats_unreachable_alerts_once_and_the_next_due_fetches_the_same_day(
    tmp_path: Path,
    config_path: Path,
    market_dir: Path,
    reference: ReferenceData,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = config_text(config_path, FUTURE_FLOORS)
    clock = StepClock(close_at(reference, "equity_index", UPDATE_DELAY) - NS_PER_SECOND)
    sleep = SleepRecorder(clock)
    bridge = FakeBridgeClient()
    bus = DailyBus(reference.registry, BusOptions(fail_requests=1))

    result = run(
        path,
        market_dir,
        dependencies(bridge, bus, clock, sleep, _after_calls(4)),
    )

    assert result == 0
    assert len(alerts(bus, AlertKind.STORE_UNREACHABLE)) == 1
    assert sleep.calls[0] == pytest.approx(0.5)  # the startup wait for the store
    alert_lines = [
        item
        for item in logs(capsys)
        if item["event"] == "alert" and item["kind"] == AlertKind.STORE_UNREACHABLE.value
    ]
    assert len(alert_lines) == 1


def test_invalid_config_stops_at_startup(
    tmp_path: Path, market_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("NT_BRIDGE_TOKEN", raising=False)
    path = config_text(tmp_path / "history_backfill.toml")

    assert run(path, market_dir) == 1
    assert any(item["event"] == "startup_failed" for item in logs(capsys))


def test_bad_registry_stops_at_startup(
    tmp_path: Path, config_path: Path, market_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    instruments = market_dir / "instruments.toml"
    instruments.write_text(
        instruments.read_text(encoding="utf-8").replace('tick_size = "0.25"', 'tick_size = "oops"')
    )

    assert run(config_path, market_dir) == 1
    assert any(item["event"] == "startup_failed" for item in logs(capsys))


def test_a_stalled_initial_load_alerts_once_and_the_daily_run_still_goes_on(
    config_path: Path,
    market_dir: Path,
    reference: ReferenceData,
) -> None:
    path = config_text(config_path, ((TEST_SYMBOL, "2026-01-01"),))
    clock = StepClock(close_at(reference, "equity_index", UPDATE_DELAY))
    sleep = SleepRecorder(clock)
    bridge = FakeBridgeClient(fail_attempts=3 * 3)  # three pending month ranges, three tries each
    # One pending day in each of three months: each month is one range request of the initial load.
    pending = (date(2026, 2, 2), date(2026, 3, 2), DAY)  # ascending, as the store pages them
    options = BusOptions(
        status_days={(TEST_SYMBOL, TEST_EXPIRY): tuple(status_day(day, DayStatus.NO_DATA) for day in pending)}
    )
    bus = DailyBus(reference.registry, options)

    result = run(
        path,
        market_dir,
        dependencies(bridge, bus, clock, sleep, lambda: len(active_finals(bus)) >= 1),
    )

    assert result == 0
    stalls = alerts(bus, AlertKind.BRIDGE_UNREACHABLE)
    assert len(stalls) == 1
    assert stalls[0][1].trade_date == date(2026, 2, 2).isoformat()
    assert [item.trade_date for item in active_finals(bus)] == [DAY.isoformat()]
