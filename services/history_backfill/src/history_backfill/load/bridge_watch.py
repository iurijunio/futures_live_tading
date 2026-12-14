from __future__ import annotations

from contracts.alerts import AlertKind

from history_backfill.schedule import AlertReporter, FetchObserver


class BridgeWatch:
    """Stops the initial load once the bridge has failed too many requests in a row."""

    def __init__(self, observer: FetchObserver, reporter: AlertReporter, limit: int) -> None:
        self.observer = observer
        self.reporter = reporter
        self.limit = limit

    @property
    def stalled(self) -> bool:
        return self.observer.streak >= self.limit

    async def report_stall(self) -> None:
        detail = (
            f"initial load stopped after {self.limit} bridge requests failed in a row; "
            "the next start resumes it"
        )
        await self.reporter.send(AlertKind.BRIDGE_UNREACHABLE, None, None, detail)
