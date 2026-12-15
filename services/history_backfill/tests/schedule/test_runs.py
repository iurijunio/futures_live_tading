from __future__ import annotations

import asyncio
import json
from datetime import UTC, date, datetime, timedelta

import pytest
from backfill_support import TEST_SYMBOL, session_bounds, windows_for
from contracts.alerts import AlertKind
from contracts.bar_store import ContractKey
from contracts.reference import ReferenceData
from daily_support import DailyBus, FakeBridgeClient, SleepRecorder, StepClock
from domain.bars import to_ns
from domain.calendar import session_close
from domain.expiry import Contract, ExpiryCalendar, generate_contracts
from history_backfill.config import RetryConfig
from history_backfill.day import DayBackfill
from history_backfill.fetch import DayFetcher
from history_backfill.schedule import AlertReporter, DailyRuns, FetchObserver, RunDue
from history_backfill.store import AlertPublisher, StoreClient
from nats.errors import Error as NatsError

DAY = date(2026, 4, 1)
AT = to_ns(datetime(2026, 4, 20, 12, tzinfo=UTC))


class FailingPublisher:
    async def publish(self, subject: str, payload: bytes) -> None:
        raise NatsError("no NATS servers available")


def contract_for(reference: ReferenceData) -> Contract:
    instrument = reference.registry.get(TEST_SYMBOL)
    group = instrument.calendar_group
    calendar = ExpiryCalendar(reference.calendar_groups[group], reference.holidays[group])
    contracts = generate_contracts(instrument, calendar, 2026, 2026)
    return next(item for item in contracts if item.expiry == "2026-04")


def test_a_day_before_its_close_is_written_but_never_marked_final(
    reference: ReferenceData,
) -> None:
    bus = DailyBus(reference.registry)
    group = reference.registry.get(TEST_SYMBOL).calendar_group
    close = session_close(DAY, reference.calendar_groups[group], reference.holidays[group])
    assert close is not None
    clock = StepClock(to_ns(close) - 1)
    sleep = SleepRecorder(clock)
    client = FakeBridgeClient()
    observer = FetchObserver(DayFetcher(client, clock, sleep, RetryConfig()), 3)
    reporter = AlertReporter(AlertPublisher(bus), clock)
    backfill = DayBackfill(
        observer, StoreClient(bus, reference.registry), reporter.alerts, windows_for(reference), clock
    )
    runs = DailyRuns(backfill, reporter, observer)
    end = session_bounds(reference, DAY)[1]
    due = RunDue(
        to_ns(close + timedelta(minutes=30)),
        DAY,
        group,
        (contract_for(reference),),
    )

    assert asyncio.run(runs.execute(due))
    assert clock.now < to_ns(close)
    assert to_ns(close) == end
    assert len(bus.writes) == 1
    assert bus.writes[0].fetch_record.fetched_at < to_ns(close)
    assert bus.finals == []
    assert [alert.kind for _, alert in bus.published] == [AlertKind.DAY_NOT_FINAL]


def test_reporter_logs_one_alert_with_ac14_fields(
    reference: ReferenceData,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bus = DailyBus(reference.registry)
    clock = StepClock(AT)
    reporter = AlertReporter(AlertPublisher(bus), clock)

    asyncio.run(
        reporter.send(AlertKind.STORE_ERROR, ContractKey(TEST_SYMBOL, "2026-04"), "2026-04-20", "disk full")
    )

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert len(lines) == 1
    assert lines[0]["event"] == "alert"
    assert lines[0]["kind"] == AlertKind.STORE_ERROR.value
    assert lines[0]["contract"] == {"symbol": TEST_SYMBOL, "expiry": "2026-04"}
    assert lines[0]["trade_date"] == "2026-04-20"
    assert lines[0]["detail"] == "disk full"
    assert lines[0]["at"] == AT
    assert lines[0]["timestamp"].endswith("Z")


def test_alert_is_logged_when_publish_fails(
    reference: ReferenceData,
    capsys: pytest.CaptureFixture[str],
) -> None:
    clock = StepClock(AT)
    reporter = AlertReporter(AlertPublisher(FailingPublisher()), clock)

    asyncio.run(reporter.send(AlertKind.STORE_ERROR, None, None, "publish down"))

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [line["event"] for line in lines] == ["alert", "alert_publish_failed"]
    assert lines[0]["kind"] == AlertKind.STORE_ERROR.value
    assert lines[0]["contract"] is None
    assert lines[0]["trade_date"] is None
    assert lines[0]["detail"] == "publish down"
    assert lines[0]["at"] == AT
    assert lines[1]["kind"] == AlertKind.STORE_ERROR.value
