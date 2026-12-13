from __future__ import annotations

from typing import Protocol

from contracts.alerts import AlertKind, BackfillAlert, encode_alert
from contracts.bar_store import ContractKey
from contracts.subjects import ALERTS_HISTORY_BACKFILL

from history_backfill.logging import log_event


class Publisher(Protocol):
    async def publish(self, subject: str, payload: bytes) -> None: ...


class AlertPublisher:
    """Publishes one versioned alert and the matching JSON log line."""

    def __init__(self, bus: Publisher) -> None:
        self.bus = bus

    async def send(
        self,
        kind: AlertKind,
        contract: ContractKey | None,
        trade_date: str | None,
        detail: str,
        at: int,
    ) -> None:
        fields = None if contract is None else {"symbol": contract.symbol, "expiry": contract.expiry}
        alert = BackfillAlert(
            schema_version=1,
            kind=kind,
            contract=contract,
            trade_date=trade_date,
            detail=detail,
            at=at,
        )
        await self.bus.publish(ALERTS_HISTORY_BACKFILL, encode_alert(alert))
        log_event(
            "alert",
            kind=kind.value,
            contract=fields,
            trade_date=trade_date,
            detail=detail,
            at=at,
        )
