from __future__ import annotations

import asyncio
import json
from datetime import date
from pathlib import Path

import pytest
from backfill_support import FIXED_NS, TEST_EXPIRY, TEST_SYMBOL, bar, session_bounds
from bridge_client.events import BridgeErrorEvent, BridgeEvent
from contracts.alerts import AlertKind
from contracts.bar_store import MAX_BARS_PER_BATCH, ContractKey
from contracts.bridge import BridgeErrorCode
from contracts.reference import ReferenceData
from daily_support import BusOptions, DailyBus, FakeBridgeClient, SleepRecorder, StepClock, config_text
from domain.bars import NS_PER_MINUTE
from history_backfill.command import main
from history_backfill.main import Dependencies

FIRST = "2026-04-01"
SECOND = "2026-04-02"
LAST = "2026-04-06"
TRADING_DAYS = (FIRST, SECOND, LAST)
INVALID_EXIT = 2
DISCONNECT_TRIES = 3


@pytest.fixture
def config_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("NT_BRIDGE_TOKEN", "test-token")
    return config_text(tmp_path / "history_backfill.toml")


def arguments(
    *,
    symbol: str = TEST_SYMBOL,
    expiry: str = TEST_EXPIRY,
    first: str = FIRST,
    last: str = LAST,
    force: bool = False,
) -> list[str]:
    result = ["--symbol", symbol, "--expiry", expiry, "--from", first, "--to", last]
    if force:
        result.append("--force")
    return result


def dependencies(bridge: object, bus: object, clock: StepClock) -> Dependencies:
    return Dependencies(  # type: ignore[arg-type]
        bridge_factory=lambda _config: bridge,
        bus_factory=lambda _url, _timeout: bus,
        clock=clock,
        sleep=SleepRecorder(clock),
    )


class DisconnectedBridge:
    """Answers with bars but a disconnected feed for the first three tries."""

    def __init__(self) -> None:
        self.events: asyncio.Queue[BridgeEvent] = asyncio.Queue()
        self.attempts = 0

    async def connect(self) -> None:
        return None

    async def close(self) -> None:
        return None

    async def history(self, symbol: str, expiry: str, start: int, end: int) -> tuple[object, ...]:
        self.attempts += 1
        if self.attempts <= DISCONNECT_TRIES:
            self.events.put_nowait(BridgeErrorEvent(BridgeErrorCode.DATA_DISCONNECTED, "feed down", None))
        return (bar(start, symbol=symbol, expiry=expiry),)


class OSErrorBridge:
    """A bridge whose TCP connect fails with an OS error."""

    def __init__(self) -> None:
        self.events: asyncio.Queue[BridgeEvent] = asyncio.Queue()

    async def connect(self) -> None:
        raise OSError("no listener")

    async def close(self) -> None:
        return None

    async def history(self, symbol: str, expiry: str, start: int, end: int) -> tuple[object, ...]:
        raise AssertionError("history must not be called after a failed connect")


class WideBridge:
    """Returns more than one write batch for a single trading day."""

    def __init__(self) -> None:
        self.events: asyncio.Queue[BridgeEvent] = asyncio.Queue()
        self.calls: list[tuple[str, str, int, int]] = []

    async def connect(self) -> None:
        return None

    async def close(self) -> None:
        return None

    async def history(self, symbol: str, expiry: str, start: int, end: int) -> tuple[object, ...]:
        self.calls.append((symbol, expiry, start, end))
        return tuple(
            bar(start + index * NS_PER_MINUTE, symbol=symbol, expiry=expiry)
            for index in range(MAX_BARS_PER_BATCH + 5)
        )


def test_range_is_written_and_marked_with_the_service_rules(
    config_path: Path, market_dir: Path, reference: ReferenceData
) -> None:
    bus = DailyBus(reference.registry)
    bridge = FakeBridgeClient()
    clock = StepClock(FIXED_NS)

    result = main(arguments(), config_path, market_dir, dependencies(bridge, bus, clock))

    assert result == 0
    assert len(bus.writes) == len(TRADING_DAYS)
    assert all(item.contract == ContractKey(TEST_SYMBOL, TEST_EXPIRY) for item in bus.writes)
    assert [item.trade_date for item in bus.finals] == list(TRADING_DAYS)
    assert all(item.contract == ContractKey(TEST_SYMBOL, TEST_EXPIRY) for item in bus.finals)
    assert bridge.calls == [
        (TEST_SYMBOL, TEST_EXPIRY, *session_bounds(reference, date.fromisoformat(day)))
        for day in TRADING_DAYS
    ]
    assert all(not item.force for item in bus.writes)
    assert all(item.fetch_record.caller == "history_backfill" for item in bus.writes)
    assert all(item.fetch_record.complete for item in bus.finals)
    assert all(item.fetch_record.connected_after for item in bus.finals)


def test_force_is_sent_on_every_batch(config_path: Path, market_dir: Path, reference: ReferenceData) -> None:
    bus = DailyBus(reference.registry)
    bridge = WideBridge()
    clock = StepClock(FIXED_NS)

    result = main(
        arguments(first=FIRST, last=FIRST, force=True),
        config_path,
        market_dir,
        dependencies(bridge, bus, clock),
    )

    assert result == 0
    assert [len(item.bars) for item in bus.writes] == [MAX_BARS_PER_BATCH, 5]
    assert all(item.force for item in bus.writes)
    assert len(bus.finals) == 1


@pytest.mark.parametrize(
    ("argv", "argument"),
    [
        (arguments(symbol="NOPE"), "--symbol"),
        (arguments(expiry="2026-05"), "--expiry"),
        (arguments(expiry="2026-13"), "--expiry"),
        (arguments(first=LAST, last=FIRST), "--from"),
    ],
)
def test_invalid_arguments_name_the_argument(
    argv: list[str],
    argument: str,
    config_path: Path,
    market_dir: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(argv, config_path, market_dir) == INVALID_EXIT
    assert argument in capsys.readouterr().err


def test_bridge_unreachable_alerts_and_returns_a_non_zero_exit(
    config_path: Path, market_dir: Path, reference: ReferenceData
) -> None:
    bus = DailyBus(reference.registry)
    bridge = FakeBridgeClient(fail_attempts=3)
    clock = StepClock(FIXED_NS)

    result = main(
        arguments(last=FIRST),
        config_path,
        market_dir,
        dependencies(bridge, bus, clock),
    )

    assert result == 1
    assert [item[1].kind for item in bus.published] == [AlertKind.BRIDGE_UNREACHABLE]
    assert bus.published[0][1].contract == ContractKey(TEST_SYMBOL, TEST_EXPIRY)
    assert bus.published[0][1].trade_date == FIRST
    assert bus.finals == []


def test_bridge_connect_oserror_alerts_bridge_unreachable(
    config_path: Path, market_dir: Path, reference: ReferenceData
) -> None:
    bus = DailyBus(reference.registry)
    bridge = OSErrorBridge()
    clock = StepClock(FIXED_NS)

    result = main(
        arguments(last=FIRST),
        config_path,
        market_dir,
        dependencies(bridge, bus, clock),
    )

    assert result == INVALID_EXIT
    assert [item[1].kind for item in bus.published] == [AlertKind.BRIDGE_UNREACHABLE]


def test_bus_connect_failure_alerts_and_returns_a_startup_exit(
    config_path: Path,
    market_dir: Path,
    reference: ReferenceData,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bus = DailyBus(reference.registry, BusOptions(connect_failures=1))
    bridge = FakeBridgeClient()
    clock = StepClock(FIXED_NS)

    result = main(
        arguments(last=FIRST),
        config_path,
        market_dir,
        dependencies(bridge, bus, clock),
    )

    assert result == INVALID_EXIT
    assert [item[1].kind for item in bus.published] == [AlertKind.STORE_UNREACHABLE]
    alert_lines = [
        json.loads(line) for line in capsys.readouterr().out.splitlines() if '"event":"alert"' in line
    ]
    assert len(alert_lines) == 1
    assert alert_lines[0]["kind"] == AlertKind.STORE_UNREACHABLE.value


def test_nats_unreachable_alerts_and_returns_a_non_zero_exit(
    config_path: Path, market_dir: Path, reference: ReferenceData
) -> None:
    bus = DailyBus(reference.registry, BusOptions(fail_requests=1))
    bridge = FakeBridgeClient()
    clock = StepClock(FIXED_NS)

    result = main(
        arguments(last=FIRST),
        config_path,
        market_dir,
        dependencies(bridge, bus, clock),
    )

    assert result == 1
    assert [item[1].kind for item in bus.published] == [AlertKind.STORE_UNREACHABLE]
    assert bus.finals == []


def test_a_dependency_error_after_a_failed_fetch_does_not_fail_the_next_day(
    config_path: Path, market_dir: Path, reference: ReferenceData
) -> None:
    bus = DailyBus(reference.registry, BusOptions(fail_requests=1))
    bridge = DisconnectedBridge()
    clock = StepClock(FIXED_NS)

    result = main(
        arguments(last=SECOND),
        config_path,
        market_dir,
        dependencies(bridge, bus, clock),
    )

    assert result == 1
    assert [item.trade_date for item in bus.finals] == [SECOND]
    assert [item[1].kind for item in bus.published] == [AlertKind.STORE_UNREACHABLE]


def test_a_store_error_returns_a_non_zero_exit(
    config_path: Path, market_dir: Path, reference: ReferenceData
) -> None:
    bus = DailyBus(reference.registry, BusOptions(final_error_calls=frozenset({1})))
    bridge = FakeBridgeClient()
    clock = StepClock(FIXED_NS)

    result = main(
        arguments(last=SECOND),
        config_path,
        market_dir,
        dependencies(bridge, bus, clock),
    )

    assert result == 1
    assert [item.trade_date for item in bus.finals] == [FIRST]
    assert any(item[1].kind is AlertKind.STORE_ERROR for item in bus.published)
