from __future__ import annotations

from bar_store.batch_write.models import LoadEntry


def append(rows: list[dict[str, object]], entry: LoadEntry) -> None:
    rows.append(
        {
            "symbol": entry.contract.symbol,
            "expiry": entry.contract.expiry,
            "trade_date": entry.trade_date,
            "caller": entry.fetch_record.caller,
            "requested_start": entry.fetch_record.requested_start,
            "requested_end": entry.fetch_record.requested_end,
            "inserted": entry.inserted,
            "corrected": entry.corrected,
            "unchanged": entry.unchanged,
            "flagged": entry.flagged,
            "first_ts": entry.first_ts,
            "last_ts": entry.last_ts,
            "forced": entry.forced,
            "duration_ns": entry.duration_ns,
            "written_at": entry.written_at,
        }
    )
