from __future__ import annotations

from datetime import date

from bridge_client import BridgeClientError
from contracts.alerts import AlertKind
from contracts.bar_store import StatusDay
from domain.expiry import Contract
from service_kit.logging import log_event

from history_backfill.day import DayBackfill, DayInput, DayResult
from history_backfill.dependencies import log_unexpected_error
from history_backfill.fetch import FetchOutcome, FetchResult
from history_backfill.holes import ranges_text
from history_backfill.holes.retry import ask_hole
from history_backfill.load.bridge_watch import BridgeWatch
from history_backfill.load.planner import DayClass, LoadPlanner, classify, holds_data
from history_backfill.load.summary import summarize
from history_backfill.schedule import FetchObserver
from history_backfill.store import StoreReplyError, StoreUnreachableError

WALK_DONE = "done"
PENDING_UNKNOWN = "unknown"


class InitialLoad:
    """Walks each symbol's contracts newest first, one range of months per request."""

    def __init__(
        self,
        planner: LoadPlanner,
        backfill: DayBackfill,
        observer: FetchObserver,
        watch: BridgeWatch,
    ) -> None:
        self.planner = planner
        self.backfill = backfill
        self.observer = observer
        self.watch = watch
        self.fault = False  # stored bars contradict unknown while it trades: a setup fault
        self.outage: str | None = None  # why the load stopped: "bridge", "store", or "unexpected"
        self.stall: tuple[str, str] | None = None  # contract and day where the last outage stopped it
        self.visited: list[Contract] = []  # every contract the walk reached, for the summary
        self.reach: dict[tuple[str, str], date] = {}  # the oldest day the walk asked for each contract
        self.store_reported = False
        self.holes_started = False
        self.holes_asked: set[tuple[str, date]] = set()

    async def run(self) -> bool:
        """False when a dependency stopped the whole load; the next start resumes it.

        A setup fault stops only the symbol it happened on: the bridge is shared, the setup is not.
        The summary is logged however the load ends.
        """
        self.store_reported = False
        self.outage = None
        self.fault = False
        self.watch.reset()
        if self.backfill is not None and not self.holes_started:
            self.backfill.holes.begin_start()
            self.holes_started = True
        try:
            symbols = self.planner.symbols()
            for symbol in symbols:
                if not await self._load_symbol(symbol):
                    return False
            for symbol in symbols:
                await self._retry_holes(symbol)
                if self._stopped():
                    return await self._stop(symbol)
            return True
        except Exception as exc:  # noqa: BLE001 - logged with traceback, never labelled as an outage
            await self._failed(exc)
            return False
        finally:
            await self._summarize()

    async def _failed(self, exc: Exception) -> None:
        """Only an unreachable dependency is an outage worth waiting and resuming for."""
        if isinstance(exc, StoreUnreachableError):
            self.outage = "store"
            self.stall = self._position_parts()
            await self._report_store(str(exc))
        elif isinstance(exc, StoreReplyError):
            self.outage = None  # a typed reply is an error to report, not an outage to wait for
            await self.watch.reporter.send(AlertKind.STORE_ERROR, None, None, str(exc))
        elif isinstance(exc, (BridgeClientError, OSError)):
            self.outage = "bridge"
            self.stall = self._position_parts()
            await self._report_bridge(str(exc))
        else:
            self.outage = "unexpected"
            log_unexpected_error("initial_load", exc)

    async def _report_store(self, detail: str) -> None:
        """Sends one store_unreachable alert per load, however many store calls fail."""
        if self.store_reported:
            return
        self.store_reported = True
        await self.watch.reporter.send(AlertKind.STORE_UNREACHABLE, None, None, detail)

    async def _report_bridge(self, detail: str) -> None:
        key, day = self.watch.position if self.watch.position is not None else (None, None)
        await self.watch.reporter.send(AlertKind.BRIDGE_UNREACHABLE, key, day, detail)

    async def _summarize(self) -> None:
        """One line per visited contract, from the oldest day the walk asked for it.

        The load has already ended, so a store failure is reported once and the summary stops there.
        """
        for contract in self.visited:
            first = self.reach.get((contract.symbol, contract.expiry))
            if first is None:
                continue
            try:
                last = min(contract.last_minute.date(), self.planner.today())
                days = await self.planner.status(contract, first, last)
            except StoreUnreachableError as exc:
                await self._report_store(str(exc))
                return
            except StoreReplyError as exc:
                await self.watch.reporter.send(AlertKind.STORE_ERROR, None, None, str(exc))
                return
            except Exception as exc:  # noqa: BLE001 - logged with traceback, summary stops there
                log_unexpected_error("load_summary", exc)
                return
            found = summarize(days)
            log_event(
                "contract_summary",
                symbol=contract.symbol,
                expiry=contract.expiry,
                days_with_bars=found.days_with_bars,
                bars=found.bars,
                first_day=found.first_day,
                last_day=found.last_day,
                days_not_final=found.days_not_final,
            )

    async def _load_symbol(self, symbol: str) -> bool:
        self.fault = False
        limit = self.planner.contract_limit(symbol)
        misses = 0
        for contract in self.planner.forward(symbol):
            self._visit(contract)
            found = await self._walk(contract)
            if self._stopped():
                return await self._stop(symbol)
            misses = 0 if found else misses + 1
            if misses >= limit:
                break
        misses = 0
        today = self.planner.today()
        for contract in self.planner.contracts(symbol):
            self._visit(contract)
            found = await self._walk(contract)
            if self._stopped():
                return await self._stop(symbol)
            if found:
                misses = 0
            elif contract.last_minute.date() < today:
                misses += 1
                if misses >= limit:
                    break
        if self._stopped():
            return await self._stop(symbol)
        return True

    async def _retry_holes(self, symbol: str) -> None:
        holes = self.backfill.holes.detect(symbol, self.planner.windows.reference)
        if not holes:
            return
        dates = ranges_text([hole.trade_date for hole in holes])
        await self.watch.reporter.send(
            AlertKind.SOURCE_HOLE, None, None, f"source holes for {symbol}: {dates}"
        )
        for hole in holes:
            key = (hole.symbol, hole.trade_date)
            if key in self.holes_asked:
                continue
            self.holes_asked.add(key)
            await ask_hole(hole, self.backfill)
            if self._stopped():
                return

    def _stopped(self) -> bool:
        return self.fault or self.watch.stalled

    async def _stop(self, symbol: str) -> bool:
        if self.watch.stalled:
            self.outage = "bridge"
            self.stall = self._position_parts()
            await self.watch.report_stall()
            return False
        log_event("initial_load_stopped", reason="setup_fault", symbol=symbol, position=self._position())
        return True

    def _position_parts(self) -> tuple[str, str] | None:
        if self.watch.position is None:
            return None
        key, day = self.watch.position
        return (f"{key.symbol} {key.expiry}", day)

    def _position(self) -> str:
        if self.watch.position is None:
            return ""
        key, day = self.watch.position
        return f"{key.symbol} {key.expiry} {day}"

    def _visit(self, contract: Contract) -> None:
        if contract not in self.visited:
            self.visited.append(contract)

    async def _walk(self, contract: Contract) -> bool:
        """True when the contract has bars somewhere in its history the walk reached."""
        limit = self.planner.empty_limit(contract.symbol)
        found = False
        empties = 0
        key = (contract.symbol, contract.expiry)
        stop_after_unknown = False
        for first, last in self.planner.ranges(contract):
            if self._stopped():
                return found
            self.reach[key] = min(first, self.reach.get(key, first))
            days = await self.planner.status(contract, first, last)
            self.backfill.holes.observe(contract, days)
            if stop_after_unknown:
                await self._mark_unknown_days(contract, days)
                empties += 1
                if empties >= limit:
                    return found
                continue
            unknown, held, pending = await self._range(contract, first, last, days)
            if held:
                found, empties = True, 0
            elif not pending:
                empties += 1  # every day answered with no bars, or nothing to answer
            if unknown:
                has_bars = found or await self._stored(contract)
                if pending or has_bars:
                    return has_bars
                stop_after_unknown = True
                if empties >= limit:
                    return found
                continue
            if empties >= limit:
                return found
        return found

    async def _mark_unknown_days(self, contract: Contract, days: list[StatusDay]) -> None:
        """The source does not know the contract: finish its stop cycle without asking it again."""
        pending = [date.fromisoformat(day.trade_date) for day in days if classify(day) is DayClass.PENDING]
        if not pending:
            return
        outcome = FetchOutcome(True, True, True, 1, self.backfill.clock(), unknown_contract=True)
        inputs = []
        for day in pending:
            start, end = self.planner.session_span(contract.symbol, day)
            inputs.append(DayInput(day, FetchResult((), outcome), (start, end)))
        results = await self.backfill.settle_many(contract, inputs)
        self.fault = self.fault or any(result.fault for result in results)

    async def _stored(self, contract: Contract) -> bool:
        """True when the store already holds bars for the contract, anywhere in its history."""
        first, last = self.planner.history_span(contract)
        days = await self.planner.status(contract, first, last)
        return any(holds_data(day) for day in days)

    async def _range(
        self, contract: Contract, first: date, last: date, days: list[StatusDay]
    ) -> tuple[bool, bool, bool]:
        """Returns unknown, held-data and still-pending for one range from its one status question."""
        pending = sorted(
            date.fromisoformat(day.trade_date) for day in days if classify(day) is DayClass.PENDING
        )
        held = any(holds_data(day) for day in days)
        if not pending:
            return False, held, False
        self.watch.at(contract, pending[0])
        span = (
            self.planner.session_span(contract.symbol, pending[0])[0],
            self.planner.session_span(contract.symbol, pending[-1])[1],
        )
        result = await self.observer.fetch_range(contract.symbol, contract.expiry, *span)
        if not result.outcome.complete and not result.outcome.unknown_contract:
            return False, held, True  # incomplete: the range stays pending for the next start
        results = await self._settle(contract, pending, result, span, days)
        pending_after = any(_result_pending(item) for item in results)
        held_after = held or any(item.has_bars for item in results)
        return result.outcome.unknown_contract, held_after, pending_after

    async def _settle(
        self,
        contract: Contract,
        pending: list[date],
        result: FetchResult,
        span: tuple[int, int],
        statuses: list[StatusDay],
    ) -> list[DayResult]:
        self._log_closed_day_bars(contract, result)
        inputs: list[DayInput] = []
        key = {"symbol": contract.symbol, "expiry": contract.expiry}
        for day in pending:
            self.watch.at(contract, day)
            start, end = self.planner.session_span(contract.symbol, day)
            bars = tuple(item for item in result.bars if start <= item.ts < end)
            answer = FetchResult(bars, result.outcome)
            chosen_span = span
            if not bars and self._should_reask(contract, day, statuses, result):
                second = await self.observer.fetch_range(contract.symbol, contract.expiry, start, end)
                second_bars = tuple(item for item in second.bars if start <= item.ts < end)
                day_str = day.isoformat()
                if second_bars:
                    log_event(
                        "first_answer_short",
                        contract=key,
                        trade_date=day_str,
                        bars=len(second_bars),
                    )
                else:
                    log_event("day_reasked_empty", contract=key, trade_date=day_str)
                answer = FetchResult(second_bars, second.outcome)
                chosen_span = (start, end)
            inputs.append(DayInput(day, answer, chosen_span))
        results = await self.backfill.settle_many(contract, inputs)
        for outcome in results:
            self.fault = self.fault or outcome.fault
            if self._stopped():
                return results
        return results

    def _log_closed_day_bars(self, contract: Contract, result: FetchResult) -> None:
        by_day: dict[date, list[int]] = {}
        for bar in result.bars:
            day = self.planner.day_for_ts(contract.symbol, bar.ts)
            if not self.planner.has_session(contract.symbol, day):
                by_day.setdefault(day, []).append(bar.ts)
        for day, stamps in sorted(by_day.items()):
            log_event(
                "bars_on_closed_day",
                contract={"symbol": contract.symbol, "expiry": contract.expiry},
                trade_date=day.isoformat(),
                count=len(stamps),
                first_ts=min(stamps),
                last_ts=max(stamps),
                reason="no_session",
            )

    def _should_reask(
        self,
        contract: Contract,
        day: date,
        statuses: list[StatusDay],
        result: FetchResult,
    ) -> bool:
        if not self.planner.has_session(contract.symbol, day):
            return False
        earlier = any(
            date.fromisoformat(item.trade_date) < day and _status_has_bars(item) for item in statuses
        )
        return earlier or bool(result.bars)


def _result_pending(result: DayResult) -> bool:
    return result.status is None or result.error is not None


def _status_has_bars(day: StatusDay) -> bool:
    return holds_data(day) and any(group.ranges for group in day.minutes)
