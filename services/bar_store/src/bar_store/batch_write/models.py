from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime

from contracts.bar_store import ContractKey, FetchRecord
from domain.bar_quality.models import QualityBar
from domain.calendar import HolidayTable, WeeklySchedule
from domain.expiry import Contract
from domain.registry import Instrument


@dataclass(frozen=True, slots=True)
class BarValues:
    ts: int
    open: int
    high: int
    low: int
    close: int
    volume: int

    @classmethod
    def from_row(cls, row: Mapping[str, object]) -> BarValues:
        return cls(
            ts=int(row["ts"]),
            open=int(row["open"]),
            high=int(row["high"]),
            low=int(row["low"]),
            close=int(row["close"]),
            volume=int(row["volume"]),
        )

    @classmethod
    def from_message(cls, bar: QualityBar) -> BarValues:
        return cls(bar.ts, bar.open, bar.high, bar.low, bar.close, bar.volume)


@dataclass(frozen=True, slots=True)
class FetchTime:
    fetched_at: datetime


@dataclass(frozen=True, slots=True)
class ContractContext:
    contract: Contract
    instrument: Instrument
    schedule: WeeklySchedule
    holidays: HolidayTable


@dataclass(frozen=True, slots=True)
class LoadEntry:
    contract: ContractKey
    fetch_record: FetchRecord
    trade_date: date
    inserted: int
    corrected: int
    unchanged: int
    flagged: int
    first_ts: int
    last_ts: int
    forced: bool
    duration_ns: int
    written_at: datetime
