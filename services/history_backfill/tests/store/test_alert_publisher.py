import asyncio
import json

import pytest
from backfill_support import FakeBus, contract_key
from contracts.alerts import SCHEMA_VERSION as ALERT_SCHEMA_VERSION
from contracts.alerts import AlertKind, BackfillAlert, decode_alert
from contracts.bar_store import ContractKey
from contracts.reference import ReferenceData
from contracts.subjects import ALERTS_HISTORY_BACKFILL
from history_backfill.store import AlertPublisher

AT = 1_775_616_000_000_000_000


def test_alert_is_published_and_logged(reference: ReferenceData, capsys: pytest.CaptureFixture[str]) -> None:
    async def scenario() -> None:
        bus = FakeBus(reference.registry)
        publisher = AlertPublisher(bus)

        await publisher.send(
            AlertKind.STORE_ERROR,
            contract_key(),
            "2026-04-20",
            "store error final_day_guard",
            AT,
        )

        assert len(bus.published) == 1
        subject, payload = bus.published[0]
        assert subject == ALERTS_HISTORY_BACKFILL
        alert = decode_alert(payload)
        assert alert == BackfillAlert(
            schema_version=ALERT_SCHEMA_VERSION,
            kind=AlertKind.STORE_ERROR,
            contract=ContractKey(contract_key().symbol, contract_key().expiry),
            trade_date="2026-04-20",
            detail="store error final_day_guard",
            at=AT,
        )
        record = json.loads(capsys.readouterr().out.splitlines()[0])
        assert record["event"] == "alert"
        assert record["kind"] == "store_error"
        assert record["contract"] == {"symbol": contract_key().symbol, "expiry": contract_key().expiry}
        assert record["trade_date"] == "2026-04-20"
        assert record["detail"] == "store error final_day_guard"
        assert record["at"] == AT

    asyncio.run(scenario())


def test_alert_without_a_contract(reference: ReferenceData) -> None:
    async def scenario() -> None:
        bus = FakeBus(reference.registry)
        publisher = AlertPublisher(bus)

        await publisher.send(AlertKind.BRIDGE_UNREACHABLE, None, None, "no connection", AT)

        alert = decode_alert(bus.published[0][1])
        assert alert.contract is None
        assert alert.trade_date is None
        assert alert.kind is AlertKind.BRIDGE_UNREACHABLE

    asyncio.run(scenario())
