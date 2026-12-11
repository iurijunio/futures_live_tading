from collections.abc import Mapping
from dataclasses import dataclass
from datetime import time
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class CheckThresholds:
    outlier_multiple: int
    outlier_window: int
    volume_spike_multiple: int
    volume_spike_days: int
    stale_minutes: int
    final_day_change_limit: Decimal


@dataclass(frozen=True, slots=True)
class Instrument:
    symbol: str
    tick_size: Decimal
    point_value: Decimal
    calendar_group: str
    listed_months: tuple[int, ...]
    expiry_rule: str
    expiry_time: time
    expiry_time_checked: bool
    checks: CheckThresholds


class UnknownSymbolError(KeyError):
    def __init__(self, symbol: str) -> None:
        self.symbol = symbol
        super().__init__(f"unknown instrument: {symbol}")


@dataclass(frozen=True, slots=True)
class Registry:
    instruments: Mapping[str, Instrument]

    def get(self, symbol: str) -> Instrument:
        try:
            return self.instruments[symbol]
        except KeyError as exc:
            raise UnknownSymbolError(symbol) from exc

    def symbols(self) -> tuple[str, ...]:
        return tuple(self.instruments)
