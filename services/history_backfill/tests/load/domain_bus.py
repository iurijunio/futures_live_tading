from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

from backfill_support import client_config, status_day, status_result, windows_for
from bridge_client import BridgeClient, FakeBridge, FakeConfig
from contracts.bar_store import (
    SCHEMA_VERSION,
    MarkFinal,
    MarkFinalResult,
    MinuteStatusRange,
    StatusDay,
    StatusReport,
    encode_message,
)
from contracts.bar_store import MinuteRange as StoredRange
from contracts.bridge import HistoryRequest
from contracts.reference import ReferenceData
from domain.bar_quality import bar_datetime
from domain.bar_status import DayFacts, DayStatus, DayStatusInput, FinalMark, MinuteStatus, build_day_report
from domain.bar_status.minute_status import MINUTE
from domain.bars import to_ns
from domain.calendar import HolidayTable, MinuteRange, WeeklySchedule, expected_minutes
from domain.expiry import Contract, ExpiryCalendar, generate_contracts
from history_backfill.config import RetryConfig
from history_backfill.day import DayBackfill
from history_backfill.fetch import DayFetcher
from history_backfill.load import BridgeWatch, InitialLoad, LoadPlanner
from history_backfill.schedule import AlertReporter, FetchObserver
from history_backfill.store import AlertPublisher, StoreClient
from load_support import LoadBus

RETRY = RetryConfig(first_wait=0.001, factor=2.0, tries=3)
BRIDGE_FAILURE_LIMIT = 3


def calendar_of(reference: ReferenceData, symbol: str) -> tuple[WeeklySchedule, HolidayTable]:
    group = reference.registry.get(symbol).calendar_group
    return reference.calendar_groups[group], reference.holidays[group]


def contract_for(reference: ReferenceData, symbol: str, expiry: str) -> Contract:
    instrument = reference.registry.get(symbol)
    schedule, holidays = calendar_of(reference, symbol)
    year = int(expiry[:4])
    for contract in generate_contracts(instrument, ExpiryCalendar(schedule, holidays), year, year):
        if contract.expiry == expiry:
            return contract
    raise AssertionError(f"no contract {symbol} {expiry}")


def trading_days_between(reference: ReferenceData, symbol: str, first: date, last: date) -> tuple[date, ...]:
    schedule, _ = calendar_of(reference, symbol)
    days = (first + timedelta(days=offset) for offset in range((last - first).days + 1))
    return tuple(day for day in days if expected_minutes(day, schedule))


def trading_days(reference: ReferenceData, contract: Contract) -> tuple[date, ...]:
    return trading_days_between(
        reference,
        contract.symbol,
        windows_for(reference).history_start(contract),
        contract.last_minute.date(),
    )


class DomainLoadBus(LoadBus):
    """Store fake that answers status with `domain.bar_status` rules.

    A final mark counts only as far as the domain lets it count: a day with an unverified or an
    unknown calendar keeps that calendar status whatever the load marks.
    """

    def __init__(self, reference: ReferenceData, as_of: datetime) -> None:
        super().__init__(reference.registry, {})
        self.reference = reference
        self.as_of = as_of
        self.marked: set[tuple[str, str, date]] = set()

    def status_of(self, symbol: str, expiry: str, day: date) -> DayStatus:
        return self._status_day(contract_for(self.reference, symbol, expiry), day).status

    def status_days_for(self, symbol: str, expiry: str, first: date, last: date) -> list[StatusDay]:
        """The store's status of the trading days from `first` to `last`, the range the load asks for."""
        contract = contract_for(self.reference, symbol, expiry)
        return [
            self._status_day(contract, day)
            for day in trading_days(self.reference, contract)
            if first <= day <= last
        ]

    def _status(self, message: StatusReport) -> bytes:
        self.status_requests.append(message)
        symbol = message.contract.symbol
        contract = contract_for(self.reference, symbol, message.contract.expiry)
        days = trading_days_between(
            self.reference,
            symbol,
            date.fromisoformat(message.first_trade_date),
            date.fromisoformat(message.last_trade_date),
        )
        return encode_message(status_result([self._status_day(contract, day) for day in days]), self.registry)

    def _final(self, message: MarkFinal) -> bytes:
        self.finals.append(message)
        key = message.contract
        day = date.fromisoformat(message.trade_date)
        self.marked.add((key.symbol, key.expiry, day))
        contract = contract_for(self.reference, key.symbol, key.expiry)
        status = self._status_day(contract, day).status
        return encode_message(MarkFinalResult(SCHEMA_VERSION, status), self.registry)

    def _status_day(self, contract: Contract, day: date) -> StatusDay:
        schedule, holidays = calendar_of(self.reference, contract.symbol)
        facts = DayFacts(stored=self._stored(contract, day, schedule), final=self._mark(contract, day))
        report = build_day_report(
            DayStatusInput(
                contract=contract,
                day=day,
                schedule=schedule,
                holidays=holidays,
                as_of=self.as_of,
                facts=facts,
            )
        )
        minutes = (
            [
                MinuteStatusRange(
                    status=MinuteStatus.BAR,
                    ranges=[
                        StoredRange(start=to_ns(item.start), end=to_ns(item.end)) for item in facts.stored
                    ],
                )
            ]
            if facts.stored
            else []
        )
        return status_day(
            day,
            report.status,
            kind=report.kind,
            reason=report.reason,
            minutes=minutes,
            final=facts.final is not None,
        )

    def _mark(self, contract: Contract, day: date) -> FinalMark | None:
        if (contract.symbol, contract.expiry, day) not in self.marked:
            return None
        return FinalMark(contract, day, self.as_of)

    def _stored(self, contract: Contract, day: date, schedule: WeeklySchedule) -> tuple[MinuteRange, ...]:
        session = expected_minutes(day, schedule)
        low, high = session[0].start, session[-1].end
        ranges: list[MinuteRange] = []
        for write in self.writes:
            if (write.contract.symbol, write.contract.expiry) != (contract.symbol, contract.expiry):
                continue
            for item in write.bars:
                start = bar_datetime(item.ts)
                if low <= start < high:
                    ranges.append(MinuteRange(start, start + MINUTE))
        return tuple(ranges)


def run_domain_load(
    market: Path,
    reference: ReferenceData,
    now_ns: int,
    config: FakeConfig,
    earliest: dict[str, date],
) -> tuple[DomainLoadBus, FakeBridge]:
    bus = DomainLoadBus(reference, bar_datetime(now_ns))
    store = StoreClient(bus, reference.registry)
    bridge_config = replace(config, registry=reference.registry)

    def clock() -> int:
        return now_ns

    async def scenario() -> FakeBridge:
        bridge = FakeBridge(bridge_config)
        port = await bridge.start()
        client = BridgeClient(client_config(market, port, history_timeout=2.0))
        await client.connect()
        try:
            observer = FetchObserver(DayFetcher(client, clock, asyncio.sleep, RETRY), RETRY.tries)
            alerts = AlertPublisher(bus)
            backfill = DayBackfill(observer, store, alerts, windows_for(reference), clock)
            planner = LoadPlanner(store, windows_for(reference), earliest, clock, 1)
            watch = BridgeWatch(observer, AlertReporter(alerts, clock), BRIDGE_FAILURE_LIMIT)
            await InitialLoad(planner, backfill, observer, watch).run()
        finally:
            await client.close()
            await bridge.stop()
        return bridge

    return bus, asyncio.run(scenario())


def requested_expiries(bridge: FakeBridge) -> list[str]:
    return [message.expiry for message in bridge.received if isinstance(message, HistoryRequest)]
