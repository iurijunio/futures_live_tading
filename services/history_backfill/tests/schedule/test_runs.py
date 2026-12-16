from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime

import pytest
from backfill_support import TEST_SYMBOL
from contracts.alerts import AlertKind
from contracts.bar_store import ContractKey
from contracts.reference import ReferenceData
from daily_support import DailyBus, StepClock
from domain.bars import to_ns
from history_backfill.schedule import AlertReporter
from history_backfill.store import AlertPublisher
from nats.errors import Error as NatsError

AT = to_ns(datetime(2026, 4, 20, 12, tzinfo=UTC))


class FailingPublisher:
    async def publish(self, subject: str, payload: bytes) -> None:
        raise NatsError("no NATS servers available")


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
