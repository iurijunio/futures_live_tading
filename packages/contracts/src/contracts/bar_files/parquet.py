from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

COMPRESSION = "zstd"


def write_parquet(table: pa.Table, path: Path) -> None:
    """Write a table with the one compression codec the store shares with readers."""
    pq.write_table(table, path, compression=COMPRESSION)
