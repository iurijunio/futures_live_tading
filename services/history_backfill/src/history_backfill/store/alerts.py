from __future__ import annotations

from typing import Protocol

from contracts.alerts import SCHEMA_VERSION, AlertKind, BackfillAlert, encode_alert
from contracts.bar_store import ContractKey
from contracts.subjects import ALERTS_HISTORY_BACKFILL
from service_kit.logging import log_event

from history_backfill.dependencies import log_unexpected_error
from history_backfill.store.errors import STORE_TRANSPORT_ERRORS, StoreUnreachableError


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
            schema_version=SCHEMA_VERSION,
            kind=kind,
            contract=contract,
            trade_date=trade_date,
            detail=detail,
            at=at,
        )
        log_event(
            "alert",
            kind=kind.value,
            contract=fields,
            trade_date=trade_date,
            detail=detail,
            at=at,
        )
        await self.bus.publish(ALERTS_HISTORY_BACKFILL, encode_alert(alert))

    async def send_or_log(
        self,
        kind: AlertKind,
        contract: ContractKey | None,
        trade_date: str | None,
        detail: str,
        at: int,
    ) -> None:
        """Best effort: a bus outage must not replace the failure that caused the alert."""
        try:
            await self.send(kind, contract, trade_date, detail, at)
        except (StoreUnreachableError, *STORE_TRANSPORT_ERRORS) as publish_error:
            # logged here; the alert log line is already written
            log_event(
                "alert_publish_failed",
                kind=kind.value,
                trade_date=trade_date,
                detail=str(publish_error),
            )
        except Exception as exc:  # noqa: BLE001 - logged with traceback, alerting keeps going
            log_unexpected_error("alert_publish", exc)
