from datetime import UTC, date, datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from contracts.bar_files import (
    BARS_SCHEMA,
    TABLE_NAMES,
    TABLE_SCHEMAS,
    UTC_NS,
    TableName,
    write_parquet,
)
from contracts.bars import PRICE_FIELDS


def test_table_schemas_cover_every_table() -> None:
    assert set(TABLE_SCHEMAS) == set(TABLE_NAMES)


@pytest.mark.parametrize("table", list(TABLE_NAMES), ids=lambda item: item.value)
def test_schema_writes_an_empty_parquet_file(table: TableName, tmp_path: Path) -> None:
    schema = TABLE_SCHEMAS[table]
    arrays = [pa.array([], type=field.type) for field in schema]
    path = tmp_path / f"{table.value}.parquet"

    write_parquet(pa.Table.from_arrays(arrays, schema=schema), path)

    assert pq.read_schema(path) == schema


def test_write_parquet_uses_zstd(tmp_path: Path) -> None:
    moment = datetime(2026, 1, 2, tzinfo=UTC)
    table = pa.Table.from_pydict(
        {
            "symbol": ["MNQ"],
            "expiry": ["2027-03"],
            "trade_date": [date(2026, 1, 2)],
            "ts": [moment],
            "open": [2050025],
            "high": [2050050],
            "low": [2050000],
            "close": [2050025],
            "volume": [120],
            "flags": [["zero_volume"]],
            "written_at": [moment],
        },
        schema=BARS_SCHEMA,
    )
    path = tmp_path / "bars.parquet"

    write_parquet(table, path)

    metadata = pq.ParquetFile(path).metadata
    assert metadata.num_row_groups == 1
    assert {metadata.row_group(0).column(index).compression for index in range(metadata.num_columns)} == {
        "ZSTD"
    }


def test_bars_schema_types() -> None:
    assert BARS_SCHEMA.names == [
        "symbol",
        "expiry",
        "trade_date",
        "ts",
        "open",
        "high",
        "low",
        "close",
        "volume",
        "flags",
        "written_at",
    ]
    assert BARS_SCHEMA.field("trade_date").type == pa.date32()
    assert BARS_SCHEMA.field("ts").type == UTC_NS
    assert BARS_SCHEMA.field("written_at").type == UTC_NS
    assert BARS_SCHEMA.field("flags").type == pa.list_(pa.string())
    for name in (*PRICE_FIELDS, "volume"):
        assert BARS_SCHEMA.field(name).type == pa.int64()
