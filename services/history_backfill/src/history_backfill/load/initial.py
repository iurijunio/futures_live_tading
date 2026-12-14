from __future__ import annotations

from domain.expiry import Contract
from service_kit.logging import log_event

from history_backfill.day import DayBackfill
from history_backfill.load.bridge_watch import BridgeWatch
from history_backfill.load.planner import LoadPlan, LoadPlanner


class InitialLoad:
    """Drives `DayBackfill` over the planner's contracts and days, newest first."""

    def __init__(self, planner: LoadPlanner, backfill: DayBackfill, watch: BridgeWatch) -> None:
        self.planner = planner
        self.backfill = backfill
        self.watch = watch
        self.fault = False  # a day stayed open because the source's unknown answer contradicts the store

    async def run(self) -> bool:
        """False when the load stopped early (bridge down or setup fault); the next start resumes it."""
        self.fault = False
        for symbol in self.planner.symbols():
            for contract in self.planner.contracts(symbol):
                plan = await self.planner.plan(contract)
                if plan.empty:
                    break
                if await self._backfill_empty(contract, plan):
                    break
                if self._halted():
                    return await self._stop()
        return True

    def _halted(self) -> bool:
        return self.fault or self.watch.stalled

    async def _stop(self) -> bool:
        if self.fault:
            log_event("initial_load_stopped", reason="setup_fault", position=self._position())
        if self.watch.stalled:
            await self.watch.report_stall()
        return False

    def _position(self) -> str:
        if self.watch.position is None:
            return ""
        key, day = self.watch.position
        return f"{key.symbol} {key.expiry} {day}"

    async def _backfill_empty(self, contract: Contract, plan: LoadPlan) -> bool:
        """Backfills the pending days; True when the data source has no bars for the whole contract.

        The answers of this run decide it, because calendar statuses can stay unverified or unknown
        after any fetch and would otherwise keep the walk going into years without data.
        """
        if not plan.days:
            return False
        answers: list[bool] = []
        for day in plan.days:
            self.watch.at(contract, day)
            result = await self.backfill.run(contract, day)
            answers.append(result.empty)
            self.fault = self.fault or result.unknown_open
            if self._halted():
                return False
        if (await self.planner.plan(contract)).empty:
            return True
        return not plan.has_data and all(answers)
