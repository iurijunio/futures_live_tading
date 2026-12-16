from dataclasses import dataclass

from contracts.bars import BarMessage


@dataclass(frozen=True, slots=True)
class FetchOutcome:
    complete: bool
    connected_before: bool
    connected_after: bool
    tries: int
    fetched_at: int
    unknown_contract: bool = False  # the bridge answered that the data source does not know the contract

    @property
    def connected(self) -> bool:
        return self.connected_before and self.connected_after


@dataclass(frozen=True, slots=True)
class FetchResult:
    bars: tuple[BarMessage, ...]
    outcome: FetchOutcome
