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
- `storage.staged_batch_timeout_seconds` - seconds a staged or committed batch is kept in memory;
  a staged batch not committed in time is dropped and logged as `batch_dropped`, while forgetting a
  committed result is silent.
- `storage.status_cache_idle_seconds` - seconds without a status or `last_ts` query after which the
  compact parsed-file cache is released; the next query fills it again.
- `bus.nats_url` - NATS endpoint; the local server is described in `infra/nats/README.md`.

An alternative config can be passed to `bar_store.main.run(path)`.

## Subjects

All messages are `msgspec` structs from `contracts.bar_store` with `schema_version = 2`.
Errors are a typed `StoreError` reply.

| Subject | Request | Reply |
|---|---|---|
| `bar_store.write` | `WriteBars` | `WriteResult` |
| `bar_store.mark_final` | `MarkFinal` | `MarkFinalResult` |
| `bar_store.batch` | `StageBars` / `CommitBatch` | `StageBarsResult` / `CommitBatchResult` |
| `bar_store.last_ts` | `LastTs` | `LastTsResult` |
| `bar_store.status` | `StatusReport` | `StatusReportResult` |

`bar_store.batch` stages the day writes of one history request (`StageBars`) and commits them,
together with their final marks (`CommitBatch`), in one generation. `CommitBatch` lists the staged
day keys the caller expects; a stage list that does not match the store rejects the whole batch with
`unknown_batch` and stores and marks nothing, while an empty staged list commits final marks alone
(`final_no_data`). Every day gets its own result; a rejected day does not reject the others. Staging
the same batch, contract and day again replaces that day's bars; committing the same batch again
returns the committed result without a new commit. An expired or unknown batch returns
`unknown_batch`, never success.

The manifest and all files use storage version 2: bars stay one file per symbol-year and the small
tables are grouped by contract (`fetch_records/<symbol>/<expiry>/...`, etc.), so a commit rewrites
only the touched groups. A version 1 store (one bar file per day, flat small tables) opens without a
manual step: startup migrates it to version 2 and keeps its bars.

`bar_store.last_ts` returns the greatest stored `ts` for one contract, or `null`. `bar_store.status`
returns each trading day in date order with its status, kind, reason, calendar row when one applies,
and minute ranges grouped by minute status. It stops before the encoded reply would pass 1 MB; the
caller reads the last `trade_date` and asks again from the next day to get the rest. Status rules
live in `domain.bar_status`. Parsed files are kept as compact int64 runs grouped by contract and are
released after `storage.status_cache_idle_seconds` without queries. Query errors are always typed replies; `OSError` maps to
`storage_failure`, and the JSON log records them as `query_rejected`.

## Tests

`uv run pytest` uses a fake bus, so NATS and NinjaTrader are not needed. `uv run ruff check .` and
`uv run ruff format --check .` enforce style.
