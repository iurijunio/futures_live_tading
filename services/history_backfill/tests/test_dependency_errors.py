from __future__ import annotations

import ast
import asyncio
import importlib
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from backfill_support import TEST_SYMBOL, windows_for
from contracts.alerts import AlertKind, BackfillAlert, decode_alert
from contracts.bar_store import StoreErrorCode
from contracts.reference import ReferenceData
from daily_support import StepClock
from domain.bars import to_ns
from domain.expiry import Contract, generate_contracts
from history_backfill.config import RetryConfig
from history_backfill.day import DayBackfill
from history_backfill.dependency_gate import Dependencies, GateAlerts, wait_for_store
from history_backfill.fetch import FetchOutcome, FetchResult
from history_backfill.load import BridgeWatch, InitialLoad, LoadPlanner
from history_backfill.main import Runtime, Service, close_dependencies
from history_backfill.schedule import AlertReporter, DailyRuns, FetchObserver, RunDue
from history_backfill.store import AlertPublisher, StoreReplyError, StoreUnreachableError
from history_backfill.store.readiness import WaitResult
from nats.errors import NoRespondersError

ROOT = Path(__file__).resolve().parents[3]
SERVICES = ("history_backfill", "bar_store")
SKIPPED_DIRS = frozenset({".venv", ".git", ".flow", "__pycache__"})
DAY = date(2026, 4, 1)
CLOCK_NS = to_ns(datetime(2026, 4, 20, 12, tzinfo=UTC))
RETRY = RetryConfig(first_wait=0.5, factor=2.0, tries=3)


def _module_names(service: str) -> list[str]:
    source = ROOT / "services" / service / "src"
    names: list[str] = []
    for path in source.rglob("*.py"):
        parts = list(path.relative_to(source).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts.pop()
        names.append(".".join(parts))
    return sorted(names)


def test_every_module_of_both_services_imports() -> None:
    for service in SERVICES:
        names = _module_names(service)
        assert names
        for name in names:
            importlib.import_module(name)


def _python_sources() -> list[Path]:
    return [path for path in ROOT.rglob("*.py") if not any(part in SKIPPED_DIRS for part in path.parts)]


def _except_nested_lines(tree: ast.AST, tuple_names: set[str]) -> list[int]:
    lines: list[int] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ExceptHandler) or not isinstance(node.type, ast.Tuple):
            continue
        for item in node.type.elts:
            if isinstance(item, ast.Starred):
                if isinstance(item.value, (ast.Tuple, ast.List)):
                    lines.append(node.lineno)
                    break
                continue
            if isinstance(item, (ast.Tuple, ast.List)) or (
                isinstance(item, ast.Name) and item.id in tuple_names
            ):
                lines.append(node.lineno)
                break
    return lines


def test_no_except_clause_nests_a_tuple() -> None:
    parsed = [(path, ast.parse(path.read_text(encoding="utf-8"))) for path in _python_sources()]
    tuple_names: set[str] = set()
    for _path, tree in parsed:
        for node in tree.body:
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Tuple):
                tuple_names.update(target.id for target in node.targets if isinstance(target, ast.Name))
    problems = {
        str(path.relative_to(ROOT)): _except_nested_lines(tree, tuple_names)
        for path, tree in parsed
        if _except_nested_lines(tree, tuple_names)
    }
    assert problems == {}


class ErrorBus:
    """Answers no store request and publishes alerts in memory."""

    def __init__(self, error: BaseException) -> None:
        self.error = error
        self.published: list[tuple[str, bytes]] = []

    async def connect(self) -> None:
        return None

    async def request(self, subject: str, payload: bytes) -> bytes:
        raise self.error

    async def publish(self, subject: str, payload: bytes) -> None:
        self.published.append((subject, payload))

    def alerts(self) -> list[BackfillAlert]:
        return [decode_alert(payload) for _subject, payload in self.published]


class EmptySymbolsPlanner:
    """A planner with no symbols to walk, so `run` reaches only its summary."""

    def __init__(self, error: BaseException) -> None:
        self.error = error

    def symbols(self) -> tuple[str, ...]:
        return ()

    def today(self) -> date:
        return DAY

    async def status(self, contract: Contract, first: date, last: date) -> list[Any]:
        raise self.error


def _contract(reference: ReferenceData) -> Contract:
    instrument = reference.registry.get(TEST_SYMBOL)
    calendar = windows_for(reference).calendar(TEST_SYMBOL)
    return generate_contracts(instrument, calendar, 2026, 2026)[0]


def _clock() -> int:
    return CLOCK_NS


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(StoreReplyError(StoreErrorCode.STORAGE_FAILURE, "disk full"), id="store_reply"),
        pytest.param(
            StoreUnreachableError("nats: no responders available for request"),
            id="store_unreachable",
        ),
    ],
)
def test_store_failing_during_the_summary_alerts_once_without_crashing(
    reference: ReferenceData, error: BaseException
) -> None:
    bus = ErrorBus(error)
    alert_publisher = AlertPublisher(bus)
    watch = BridgeWatch(cast(FetchObserver, None), AlertReporter(alert_publisher, _clock), 1)
    load = InitialLoad(
        cast(LoadPlanner, EmptySymbolsPlanner(error)),
        cast(DayBackfill, None),
        cast(FetchObserver, None),
        watch,
    )
    contract = _contract(reference)
    load.visited = [contract]
    load.reach = {(contract.symbol, contract.expiry): DAY}

    result = asyncio.run(load.run())

    assert result is True
    found = bus.alerts()
    expected = AlertKind.STORE_ERROR if isinstance(error, StoreReplyError) else AlertKind.STORE_UNREACHABLE
    assert [alert.kind for alert in found] == [expected]
    assert str(error) in found[0].detail


def test_unexpected_error_during_summary_is_logged_not_alerted(
    reference: ReferenceData,
    capsys: pytest.CaptureFixture[str],
) -> None:
    error = ValueError("bug in summary")
    bus = ErrorBus(error)
    watch = BridgeWatch(
        cast(FetchObserver, None),
        AlertReporter(AlertPublisher(bus), _clock),
        1,
    )
    load = InitialLoad(
        cast(LoadPlanner, EmptySymbolsPlanner(error)),
        cast(DayBackfill, None),
        cast(FetchObserver, None),
        watch,
    )
    contract = _contract(reference)
    load.visited = [contract]
    load.reach = {(contract.symbol, contract.expiry): DAY}

    result = asyncio.run(load.run())

    assert result is True
    assert bus.alerts() == []
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    unexpected = [line for line in lines if line["event"] == "unexpected_error"]
    assert len(unexpected) == 1
    assert unexpected[0]["where"] == "load_summary"
    assert "Traceback (most recent call last)" in unexpected[0]["traceback"]


class FailingClose:
    def __init__(self, error: BaseException) -> None:
        self.error = error
        self.calls = 0

    async def close(self) -> None:
        self.calls += 1
        raise self.error


def test_close_dependencies_logs_real_dependency_errors(
    capsys: pytest.CaptureFixture[str],
) -> None:
    client = FailingClose(NoRespondersError("no responders"))
    bus = FailingClose(TimeoutError("timed out"))

    asyncio.run(close_dependencies(cast(Any, client), cast(Any, bus)))

    assert (client.calls, bus.calls) == (1, 1)
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [line["event"] for line in lines] == ["close_failed", "close_failed"]


class FailingPublisher:
    async def publish(self, subject: str, payload: bytes) -> None:
        raise NoRespondersError("nats: no responders available for request")


def test_alert_publish_dependency_error_is_logged(capsys: pytest.CaptureFixture[str]) -> None:
    publisher = AlertPublisher(cast(Any, FailingPublisher()))

    asyncio.run(publisher.send_or_log(AlertKind.STORE_UNREACHABLE, None, None, "detail", CLOCK_NS))

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [line["event"] for line in lines] == ["alert", "alert_publish_failed"]


class EmptyFetcher:
    async def fetch(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        return FetchResult((), FetchOutcome(True, True, True, 1, CLOCK_NS))

    async def fetch_range(self, symbol: str, expiry: str, start: int, end: int) -> FetchResult:
        return await self.fetch(symbol, expiry, start, end)


class FailingBackfill:
    def __init__(self, error: BaseException) -> None:
        self.error = error

    async def run(self, contract: Contract, trade_date: date) -> None:
        raise self.error


def test_daily_run_store_failure_alerts_once_and_returns_false(
    reference: ReferenceData,
) -> None:
    error = StoreReplyError(StoreErrorCode.STORAGE_FAILURE, "disk full")
    bus = ErrorBus(error)
    clock = StepClock(CLOCK_NS)
    observer = FetchObserver(cast(Any, EmptyFetcher()), RETRY.tries)
    reporter = AlertReporter(AlertPublisher(bus), clock)
    contract = _contract(reference)
    group = reference.registry.get(TEST_SYMBOL).calendar_group
    due = RunDue(CLOCK_NS, DAY, group, (contract,))

    backfill = cast(DayBackfill, FailingBackfill(error))
    runs = DailyRuns(backfill, reporter, observer)
    result = asyncio.run(runs.execute(due))

    assert result is False
    assert runs.outage is None  # a typed reply is not an outage to wait and retry in place
    found = bus.alerts()
    assert [alert.kind for alert in found] == [AlertKind.STORE_ERROR]
    assert str(error) in found[0].detail


def test_wait_for_store_accepts_a_typed_store_error_reply(reference: ReferenceData) -> None:
    error = StoreReplyError(StoreErrorCode.STORAGE_FAILURE, "disk full")
    bus = ErrorBus(error)
    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    deps = Dependencies(clock=_clock, sleep=sleep, stop=lambda: False)
    reporter = AlertReporter(AlertPublisher(bus), _clock)

    ready = asyncio.run(wait_for_store(cast(Any, bus), reference, RETRY, deps, GateAlerts(reporter)))

    assert ready is WaitResult.ANSWERED
    assert sleeps == []
    assert bus.alerts() == []


class FailingLoad:
    def __init__(self, error: BaseException) -> None:
        self.error = error

    async def run(self) -> bool:
        raise self.error


class RecordingRuns:
    def __init__(self) -> None:
        self.details: list[str] = []

    async def report_store(self, detail: str) -> None:
        self.details.append(detail)

    async def report_store_error(self, detail: str) -> None:
        self.details.append(detail)


async def _ready() -> bool:
    return True


def test_initial_service_step_handles_a_store_dependency_failure() -> None:
    runs = RecordingRuns()
    runtime = Runtime(_clock, cast(Any, None), _ready, lambda: None, _ready)
    error = StoreUnreachableError("nats request timed out")
    service = Service(
        cast(InitialLoad, FailingLoad(error)),
        cast(Any, None),
        cast(DailyRuns, runs),
        runtime,
    )

    asyncio.run(service._initial())

    assert runs.details == ["nats request timed out"]


def test_initial_service_step_logs_unexpected_error_without_a_store_alert(
    capsys: pytest.CaptureFixture[str],
) -> None:
    runs = RecordingRuns()
    runtime = Runtime(_clock, cast(Any, None), _ready, lambda: None, _ready)
    service = Service(
        cast(InitialLoad, FailingLoad(ValueError("bug in load"))),
        cast(Any, None),
        cast(DailyRuns, runs),
        runtime,
    )

    asyncio.run(service._initial())

    assert runs.details == []
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    unexpected = [line for line in lines if line["event"] == "unexpected_error"]
    assert len(unexpected) == 1
    assert unexpected[0]["where"] == "initial_load"
    assert "Traceback (most recent call last)" in unexpected[0]["traceback"]
