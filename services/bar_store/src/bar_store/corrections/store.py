from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime

from domain.expiry import Contract

from bar_store.batch_write.models import BarValues


def append(
    rows: list[dict[str, object]],
    contract: Contract,
    old: BarValues | Mapping[str, object],
    new: BarValues,
    changed_at: datetime,
) -> None:
    row: dict[str, object] = {
        "symbol": contract.symbol,
        "expiry": contract.expiry,
        "ts": new.ts,
        "changed_at": changed_at,
    }
    for name in ("open", "high", "low", "close", "volume"):
        row[f"old_{name}"] = getattr(old, name) if isinstance(old, BarValues) else old[name]
        row[f"new_{name}"] = getattr(new, name)
    rows.append(row)
