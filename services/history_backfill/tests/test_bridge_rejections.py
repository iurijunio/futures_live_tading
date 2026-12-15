from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from backfill_support import TEST_EXPIRY, TEST_SYMBOL, make_market, reference_from, status_day
from bridge_client import ConnectionRejectedError
from contracts.alerts import AlertKind
from contracts.bridge import BridgeErrorCode
from contracts.reference import ReferenceData
from daily_support import (
    BusOptions,
    DailyBus,
    FakeBridgeClient,
    SleepRecorder,
    StepClock,
    WindowFailureBridge,
    config_text,
)
from domain.bar_status import DayStatus
from domain.bars import to_ns
from domain.calendar import session_close
from history_backfill.main import Dependencies, run

DAY = date(2026, 4, 1)
UPDATE_DELAY = timedelta(hours=15)
PENDING = (date(2026, 2, 2), date(2026, 3, 2), DAY)
BUSY = "another client is still connected"
SECOND_ATTEMPT = 2
THIRD_ATTEMPT = 3
FIRST_WAIT = 0.5


class RejectOnceBridge(FakeBridgeClient):
    """Rejects the first hello with the given code, then accepts it."""

    def __init__(self, code: BridgeErrorCode, detail: str) -> None:
        super().__init__()
        self.code = code
        self.detail = detail

    async def connect(self) -> None:
        self.connect_calls += 1
        if self.connect_calls == 1:
            raise ConnectionRejectedError(self.code, self.detail)


class TokenAfterStallBridge(WindowFailureBridge):
    """Serves the load, then rejects every later hello after the first workload stall."""

    def __init__(self) -> None:
        super().__init__(fail_from=SECOND_ATTEMPT, fail_until=12)

    async def connect(self) -> None:
        await super().connect()
        if self.connect_calls >= SECOND_ATTEMPT:
            raise ConnectionRejectedError(BridgeErrorCode.BAD_TOKEN, "invalid token")


@dataclass(frozen=True, slots=True)
class RunCase:
    config_path: Path
    market_dir: Path
    reference: ReferenceData


@pytest.fixture
def case(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> RunCase:
    monkeypatch.setenv("NT_BRIDGE_TOKEN", "test-token")
    config_path = config_text(tmp_path / "history_backfill.toml")
    market_dir = tmp_path / "market"
    return RunCase(config_path, market_dir, reference_from(make_market(market_dir)))


def close_at(reference: ReferenceData) -> int:
    close = session_close(DAY, reference.calendar_groups["equity_index"], reference.holidays["equity_index"])
    assert close is not None
    return to_ns(close + UPDATE_DELAY)


def options() -> BusOptions:
    days = tuple(status_day(day, DayStatus.NO_DATA) for day in PENDING)
    return BusOptions(status_days={(TEST_SYMBOL, TEST_EXPIRY): days})


def alerts(bus: DailyBus, kind: AlertKind) -> list[Any]:
    return [item for item in bus.published if item[1].kind is kind]


def run_case(
    case: RunCase,
    bridge: FakeBridgeClient,
    bus: DailyBus,
    stop: Any,
    sleep: SleepRecorder | None = None,
) -> SleepRecorder:
    clock = StepClock(close_at(case.reference) - 1_000_000_000)
    if sleep is None:
        sleep = SleepRecorder(clock)
    path = config_text(case.config_path, ((TEST_SYMBOL, "2026-01-01"),))
    deps = Dependencies(
        bridge_factory=lambda _config: bridge,
        bus_factory=lambda _url, _timeout: bus,
        clock=clock,
        sleep=sleep,
        stop=stop,
    )
    assert run(path, case.market_dir, deps) == 0
    return sleep


def test_bad_version_rejection_is_a_setup_fault_without_a_wait(case: RunCase, capsys: Any) -> None:
    bridge = RejectOnceBridge(BridgeErrorCode.BAD_VERSION, "unknown protocol version: 9")
    bus = DailyBus(case.reference.registry, options())
    sleep = run_case(case, bridge, bus, lambda: bridge.connect_calls >= SECOND_ATTEMPT)

    assert bridge.connect_calls == SECOND_ATTEMPT
    assert sleep.calls == [1.0]  # only the service's wait to the next daily run
    signals = alerts(bus, AlertKind.BRIDGE_UNREACHABLE)
    assert len(signals) == 1
    assert "unknown protocol version" in signals[0][1].detail
    assert any(item.trade_date == DAY.isoformat() for item in bus.finals)  # the next run went on
    lines = [json.loads(item) for item in capsys.readouterr().out.splitlines()]
    assert not any(item["event"] == "bridge_not_answering" for item in lines)


def test_another_client_connected_is_waited_out_then_accepted(case: RunCase, capsys: Any) -> None:
    bridge = RejectOnceBridge(BridgeErrorCode.REQUEST_FAILED, BUSY)
    bus = DailyBus(case.reference.registry, options())
    sleep = run_case(
        case,
        bridge,
        bus,
        lambda: any(item.trade_date == DAY.isoformat() for item in bus.finals),
    )

    assert bridge.connect_calls == SECOND_ATTEMPT
    assert sleep.calls[0] == FIRST_WAIT
    assert len(alerts(bus, AlertKind.BRIDGE_UNREACHABLE)) == 1
    lines = [json.loads(item) for item in capsys.readouterr().out.splitlines()]
    failures = [item for item in lines if item["event"] == "bridge_not_answering"]
    assert len(failures) == 1
    assert BUSY in failures[0]["error"]
    assert any(item["event"] == "bridge_answering" and item["attempt"] == SECOND_ATTEMPT for item in lines)


def test_token_rejection_while_recovering_alerts_and_keeps_the_service_alive(
    case: RunCase, capsys: Any
) -> None:
    bridge = TokenAfterStallBridge()
    bus = DailyBus(case.reference.registry, options())
    sleep = run_case(
        case,
        bridge,
        bus,
        lambda: bridge.connect_calls >= THIRD_ATTEMPT,  # start, recovery, next daily run
    )

    assert bridge.connect_calls == THIRD_ATTEMPT
    assert 1.0 in sleep.calls  # the service waited to the next daily due instead of exiting
    signals = alerts(bus, AlertKind.BRIDGE_UNREACHABLE)
    assert sum("invalid token" in item[1].detail for item in signals) >= 1
    lines = [json.loads(item) for item in capsys.readouterr().out.splitlines()]
    assert not any(item["event"] == "bridge_not_answering" for item in lines)
