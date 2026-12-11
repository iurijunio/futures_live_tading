import pyarrow as pa

from contracts.bar_files.manifest import TableName

UTC_NS = pa.timestamp("ns", tz="UTC")

BARS_SCHEMA = pa.schema(
    [
        pa.field("symbol", pa.string(), nullable=False),
        pa.field("expiry", pa.string(), nullable=False),
        pa.field("trade_date", pa.date32(), nullable=False),
        pa.field("ts", UTC_NS, nullable=False),
        pa.field("open", pa.int64(), nullable=False),
        pa.field("high", pa.int64(), nullable=False),
        pa.field("low", pa.int64(), nullable=False),
        pa.field("close", pa.int64(), nullable=False),
        pa.field("volume", pa.int64(), nullable=False),
        pa.field("flags", pa.list_(pa.string()), nullable=False),
        pa.field("written_at", UTC_NS, nullable=False),
    ]
)

FETCH_RECORDS_SCHEMA = pa.schema(
    [
        pa.field("symbol", pa.string(), nullable=False),
        pa.field("expiry", pa.string(), nullable=False),
        pa.field("caller", pa.string(), nullable=False),
        pa.field("requested_start", UTC_NS, nullable=False),
        pa.field("requested_end", UTC_NS, nullable=False),
        pa.field("connection", pa.string(), nullable=False),
        pa.field("connected_before", pa.bool_(), nullable=False),
        pa.field("connected_after", pa.bool_(), nullable=False),
        pa.field("complete", pa.bool_(), nullable=False),
        pa.field("fetched_at", UTC_NS, nullable=False),
    ]
)

CORRECTIONS_SCHEMA = pa.schema(
    [
        pa.field("symbol", pa.string(), nullable=False),
        pa.field("expiry", pa.string(), nullable=False),
        pa.field("ts", UTC_NS, nullable=False),
        pa.field("changed_at", UTC_NS, nullable=False),
        pa.field("old_open", pa.int64(), nullable=False),
        pa.field("old_high", pa.int64(), nullable=False),
        pa.field("old_low", pa.int64(), nullable=False),
        pa.field("old_close", pa.int64(), nullable=False),
        pa.field("old_volume", pa.int64(), nullable=False),
        pa.field("new_open", pa.int64(), nullable=False),
        pa.field("new_high", pa.int64(), nullable=False),
        pa.field("new_low", pa.int64(), nullable=False),
        pa.field("new_close", pa.int64(), nullable=False),
        pa.field("new_volume", pa.int64(), nullable=False),
    ]
)

LOAD_LOG_SCHEMA = pa.schema(
    [
        pa.field("symbol", pa.string(), nullable=False),
        pa.field("expiry", pa.string(), nullable=False),
        pa.field("trade_date", pa.date32(), nullable=False),
        pa.field("caller", pa.string(), nullable=False),
        pa.field("requested_start", UTC_NS, nullable=False),
        pa.field("requested_end", UTC_NS, nullable=False),
        pa.field("inserted", pa.int64(), nullable=False),
        pa.field("corrected", pa.int64(), nullable=False),
        pa.field("unchanged", pa.int64(), nullable=False),
        pa.field("flagged", pa.int64(), nullable=False),
        pa.field("first_ts", UTC_NS, nullable=False),
        pa.field("last_ts", UTC_NS, nullable=False),
        pa.field("forced", pa.bool_(), nullable=False),
        pa.field("duration_ns", pa.int64(), nullable=False),
        pa.field("written_at", UTC_NS, nullable=False),
    ]
)

FINAL_MARKS_SCHEMA = pa.schema(
    [
        pa.field("symbol", pa.string(), nullable=False),
        pa.field("expiry", pa.string(), nullable=False),
        pa.field("trade_date", pa.date32(), nullable=False),
        pa.field("fetched_at", UTC_NS, nullable=False),
        pa.field("marked_at", UTC_NS, nullable=False),
        pa.field("changed_at", UTC_NS, nullable=True),
    ]
)

KNOWN_GAPS_SCHEMA = pa.schema(
    [
        pa.field("symbol", pa.string(), nullable=False),
        pa.field("expiry", pa.string(), nullable=False),
        pa.field("start", UTC_NS, nullable=False),
        pa.field("end", UTC_NS, nullable=False),
        pa.field("recorded_at", UTC_NS, nullable=False),
        pa.field("filled_at", UTC_NS, nullable=True),
    ]
)

TABLE_SCHEMAS = {
    TableName.BARS: BARS_SCHEMA,
    TableName.FETCH_RECORDS: FETCH_RECORDS_SCHEMA,
    TableName.CORRECTIONS: CORRECTIONS_SCHEMA,
    TableName.LOAD_LOG: LOAD_LOG_SCHEMA,
    TableName.FINAL_MARKS: FINAL_MARKS_SCHEMA,
    TableName.KNOWN_GAPS: KNOWN_GAPS_SCHEMA,
}
