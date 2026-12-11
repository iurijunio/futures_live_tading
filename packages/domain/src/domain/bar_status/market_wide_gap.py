from collections.abc import Sequence
from dataclasses import dataclass

from domain.bar_status.minute_status import intersect_ranges, normalize_ranges
from domain.calendar import MinuteRange

MINIMUM_SYMBOLS = 2


@dataclass(frozen=True, slots=True)
class ContractCoverage:
    symbol: str
    expiry: str
    bar_count: int
    missing: tuple[MinuteRange, ...]


def best_by_symbol(coverage: Sequence[ContractCoverage]) -> tuple[ContractCoverage, ...]:
    """For each symbol, keep the contract with the most stored bars that day."""
    best: dict[str, ContractCoverage] = {}
    for item in coverage:
        current = best.get(item.symbol)
        if current is None or item.bar_count > current.bar_count:
            best[item.symbol] = item
    return tuple(best.values())


def market_wide_gap(coverage: Sequence[ContractCoverage], minimum_minutes: int) -> bool:
    """A gap shared by at least two symbols, each on its best-covered contract."""
    selected = best_by_symbol(coverage)
    if len(selected) < MINIMUM_SYMBOLS or minimum_minutes <= 0:
        return False
    common = normalize_ranges(selected[0].missing)
    for item in selected[1:]:
        common = intersect_ranges(common, item.missing)
        if not common:
            return False
    return any(item.minutes >= minimum_minutes for item in common)
