from __future__ import annotations

from history_backfill.day import DayBackfill
from history_backfill.load.planner import LoadPlanner


class InitialLoad:
    """Drives `DayBackfill` over the planner's contracts and days, newest first."""

    def __init__(self, planner: LoadPlanner, backfill: DayBackfill) -> None:
        self.planner = planner
        self.backfill = backfill

    async def run(self) -> None:
        for symbol in self.planner.symbols():
            for contract in self.planner.contracts(symbol):
                plan = await self.planner.plan(contract)
                if plan.empty:
                    break
                if plan.days:
                    for day in plan.days:
                        await self.backfill.run(contract, day)
                    if (await self.planner.plan(contract)).empty:
                        break
