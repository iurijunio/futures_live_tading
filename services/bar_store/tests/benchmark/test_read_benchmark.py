from datetime import UTC, date, datetime, timedelta
from time import perf_counter

import pyarrow as pa
import pytest
from bar_store.status_report.reader import MAX_REPLY_BYTES
from contracts.bar_files import BARS_SCHEMA, TableName
from contracts.bar_store import SCHEMA_VERSION, ContractKey, LastTs, StatusReport
from domain.calendar import expected_minutes
from support import (
    FIXED_NOW,
    FRESH_SYMBOL,
    TEST_SYMBOL,
    ServiceBundle,
    encode,
    last_ts_result_from,
    report_from,
    to_ns,
)

YEAR = 2026
EXPIRY = "2026-04"
MINUTE = timedelta(minutes=1)
STATUS_LIMIT = 5.0
LAST_TS_LIMIT = 0.5
TOTAL_LIMIT = 30.0
MINIMUM_DAYS = 200


@pytest.mark.slow
def test_one_contract_year_reads_are_bounded(service: ServiceBundle) -> None:
    began_total = perf_counter()
    reference = service.writer.reference
    schedule = reference.calendar_groups["equity_index"]
    bars = _year_table(schedule)
    service.store.commit({TableName.BARS: bars}, replace_bar_groups=False)
    build_elapsed = perf_counter() - began_total

    report_request = StatusReport(
        schema_version=SCHEMA_VERSION,
        contract=ContractKey(TEST_SYMBOL, EXPIRY),
        first_trade_date=f"{YEAR}-01-01",
        last_trade_date=f"{YEAR}-12-31",
        as_of=to_ns(datetime(YEAR + 1, 1, 1, tzinfo=UTC)),
    )
    began_status = perf_counter()
    report_payload = service.bus.request("bar_store.status", encode(report_request))
    status_elapsed = perf_counter() - began_status
    report = report_from(report_payload)

    began_last = perf_counter()
    last_payload = service.bus.request(
        "bar_store.last_ts",
        encode(LastTs(schema_version=SCHEMA_VERSION, contract=ContractKey(TEST_SYMBOL, EXPIRY))),
    )
    last_elapsed = perf_counter() - began_last
    last_ts = last_ts_result_from(last_payload)
    total_elapsed = perf_counter() - began_total

    print(f"read setup: {bars.num_rows} bars, {build_elapsed:.3f}s")
    print(f"status: {status_elapsed:.3f}s, {len(report_payload)} bytes, {len(report.days)} days")
    print(f"last_ts: {last_elapsed:.3f}s, ts={last_ts.ts}")
    print(f"total: {total_elapsed:.3f}s")

    assert last_ts.ts is not None
    assert len(report.days) > MINIMUM_DAYS
    assert status_elapsed < STATUS_LIMIT
    assert last_elapsed < LAST_TS_LIMIT
    assert len(report_payload) < MAX_REPLY_BYTES
    assert total_elapsed < TOTAL_LIMIT


def _year_table(schedule: object) -> pa.Table:
    columns = {field.name: [] for field in BARS_SCHEMA}
    first = date(YEAR, 1, 1)
    for offset in range((date(YEAR, 12, 31) - first).days + 1):
        day = first + timedelta(days=offset)
        for minute_range in expected_minutes(day, schedule):  # type: ignore[arg-type]
            current = minute_range.start
            while current < minute_range.end:
                ts = to_ns(current)
                for symbol in (TEST_SYMBOL, FRESH_SYMBOL):
                    columns["symbol"].append(symbol)
                    columns["expiry"].append(EXPIRY)
                    columns["trade_date"].append(day)
                    columns["ts"].append(ts)
                    for name in ("open", "high", "low", "close"):
                        columns[name].append(1_000_000)
                    columns["volume"].append(10)
                    columns["flags"].append([])
                    columns["written_at"].append(FIXED_NOW)
                current += MINUTE
    arrays = [pa.array(columns[field.name], type=field.type) for field in BARS_SCHEMA]
    return pa.Table.from_arrays(arrays, schema=BARS_SCHEMA)
