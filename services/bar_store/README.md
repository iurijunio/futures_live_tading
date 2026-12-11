# bar_store

Single-writer storage service for one-minute futures bars. It owns the Parquet files and the
manifest; every write is committed as one generation under a single-instance lock.

## Run

From the repository root:

```sh
uv sync
uv run --package bar_store python -m bar_store.main
```

The service loads `config/market/` before it starts. A bad registry or holiday row stops it and
names the file and row. A second process on the same data folder refuses to start. Logs are JSON
lines on stdout.

## Configuration

`services/bar_store/bar_store.toml`:

- `storage.data_dir` - root of the manifest, generations and Parquet files. A relative path is
  resolved against the config file.
- `storage.keep_generations` - number of committed generations whose files remain readable.
- `storage.manifest_retries` and `storage.manifest_retry_delay` - retry settings for replacing the
  manifest on Windows.
- `storage.lock_timeout` - seconds to wait for another instance's lock.
- `bus.nats_url` - NATS endpoint; the local server is described in `infra/nats/README.md`.

An alternative config can be passed to `bar_store.main.run(path)`.

## Subjects

All messages are `msgspec` structs from `contracts.bar_store` with `schema_version = 1`.
Errors are a typed `StoreError` reply.

| Subject | Request | Reply |
|---|---|---|
| `bar_store.write` | `WriteBars` | `WriteResult` |
| `bar_store.mark_final` | `MarkFinal` | `MarkFinalResult` |
| `bar_store.last_ts` | `LastTs` | `LastTsResult` |
| `bar_store.status` | `StatusReport` | `StatusReportResult` |

`bar_store.last_ts` returns the greatest stored `ts` for one contract, or `null`. `bar_store.status`
returns each trading day in date order with its status, kind, reason, calendar row when one applies,
and minute ranges grouped by minute status. It stops before the encoded reply would pass 1 MB; the
caller reads the last `trade_date` and asks again from the next day to get the rest. Status rules
live in `domain.bar_status`. Query errors are always typed replies; `OSError` maps to
`storage_failure`, and the JSON log records them as `query_rejected`.

## Tests

`uv run pytest` uses a fake bus, so NATS and NinjaTrader are not needed. `uv run ruff check .` and
`uv run ruff format --check .` enforce style.
