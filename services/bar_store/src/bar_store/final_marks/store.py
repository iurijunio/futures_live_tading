from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime

from domain.bar_quality import bar_datetime
from domain.bar_status import FinalMark
from domain.expiry import Contract

Key = tuple[str, str, date]


def key(contract: Contract, day: date) -> Key:
    return contract.symbol, contract.expiry, day


def get(
    rows: Mapping[Key, dict[str, object]],
    contract: Contract,
    day: date,
) -> dict[str, object] | None:
    return rows.get(key(contract, day))


def put(rows: dict[Key, dict[str, object]], row: dict[str, object]) -> None:
    day = row["trade_date"]
    if not isinstance(day, date):
        raise TypeError("final mark trade_date must be a date")
    rows[(str(row["symbol"]), str(row["expiry"]), day)] = row


def make_row(
    contract: Contract,
    day: date,
    fetched_at: int,
    marked_at: datetime,
) -> dict[str, object]:
    return {
        "symbol": contract.symbol,
        "expiry": contract.expiry,
        "trade_date": day,
        "fetched_at": fetched_at,
        "marked_at": marked_at,
        "changed_at": None,
    }


def _moment(value: object) -> datetime:
    return bar_datetime(int(value)) if isinstance(value, int) else value


def to_domain(rows: Sequence[dict[str, object]], contract: Contract) -> FinalMark | None:
    for row in rows:
        if row["symbol"] != contract.symbol or row["expiry"] != contract.expiry:
            continue
        return FinalMark(
            contract=contract,
            trade_date=row["trade_date"],
            marked_at=_moment(row["marked_at"]),
            changed_at=_moment(row["changed_at"]) if row["changed_at"] is not None else None,
        )
    return None
