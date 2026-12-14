from __future__ import annotations

from datetime import date

from contracts.alerts import AlertKind
from contracts.bar_store import ContractKey
from domain.expiry import Contract

from history_backfill.schedule import AlertReporter, FetchObserver


class BridgeWatch:
    """Stops the initial load once the bridge link has been down for too many requests in a row."""

    def __init__(self, observer: FetchObserver, reporter: AlertReporter, limit: int) -> None:
        self.observer = observer
        self.reporter = reporter
        self.limit = limit
        self.position: tuple[ContractKey, str] | None = None

    def at(self, contract: Contract, day: date) -> None:
        self.position = (ContractKey(contract.symbol, contract.expiry), day.isoformat())

    @property
    def stalled(self) -> bool:
        return self.observer.streak >= self.limit

    async def report_stall(self) -> None:
        key, day = self.position if self.position is not None else (None, None)
        where = (
            "before the first day" if key is None or day is None else f"at {key.symbol} {key.expiry} {day}"
        )
        detail = (
            f"initial load stopped {where} after {self.limit} bridge requests failed in a row; "
            "the next start resumes it"
        )
        await self.reporter.send(AlertKind.BRIDGE_UNREACHABLE, key, day, detail)
