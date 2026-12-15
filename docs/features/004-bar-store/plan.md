# Plan: bar-store

## Approach
Rules first, storage second, bus last. The registry, calendar, checks, flags and status are pure code
in `domain`, each rule in one place and tested without files. Reference data (instruments, calendar
groups, holiday dates) lives in TOML files read by one loader in `contracts`, so every process reads
it the same way. The service is a thin NATS edge over a storage engine that owns the Parquet files
and the manifest, with one writer at a time.

Four runs, each reviewed and merged before the next. Every run leaves the repo building and green:
1. `001-reference-data`, then `002-registry-migration`.
2. `003-bar-rules`, then `004-status-rules`.
3. `005-store-contracts`, then `006-storage-engine`.
4. `007-write-path`, then `008-status-queries`.

Each run merges into `spec/bar-store`; `spec/bar-store` merges into `main` once, when the feature is
done, after the owner approves. Standing approval (2026-12-10): when a run's close passes every
check, the coordinator merges it, cleans its worktree and temp files and starts the next run; it
asks only when something fails.

## Constitution changes (before run 1, owner approves)
- `config/market/` holds shared reference data (instruments, calendar groups, holidays) in TOML,
  read only through `contracts.reference`. Service config stays one TOML per service.
- `packages/contracts` owns every format that crosses a process boundary: bus messages, the bar file
  schema and manifest, and the reference data files.
- The trading day is computed in `domain` from the calendar group's schedule, which is data.
- The single-instance lock uses `filelock` (pinned), so no OS-specific code is needed.

## Files and modules
Run 1
- `config/market/instruments.toml`, `calendar_groups.toml`, `holidays/<group>.toml` - real data.
  Holiday years 2019-2027 drafted; a year is declared complete only after each date was checked
  against a CME source, named per row.
- `packages/domain/src/domain/registry/` - `Instrument`, `Registry`, lookups by symbol.
- `packages/domain/src/domain/calendar/` - `WeeklySchedule`, `HolidayTable`, `trading_day(ts,
  schedule)`, expected minutes, day kind from the table.
- `packages/domain/src/domain/expiry/` - named expiry rules taking the calendar, contract generation
  with first and last trading minute. A year not declared complete marks the last day unverified.
- `packages/contracts/src/contracts/reference/` - TOML format and loader; errors name file and row.
- Task 002 threads the registry through `contracts/bars.py` (`validate_bar(bar, registry)`,
  `decode_bar`), `contracts/bridge/messages.py` and `frames.py`, and `bridge_client` (`config.py`
  loads the registry once; `client.py`, `history.py`, `live.py`, `recovery.py`, `fake.py`), with
  their tests. It then deletes `domain/instruments.py` and `domain/sessions.py`, moves
  `test_sessions.py` to the calendar tests, and adds the AC17 symbol scan.

Run 2
- `packages/domain/src/domain/batch_checks/` - reject rules: whole minute, duplicate in batch,
  contract life, live bar, wrong contract, final mark before close, 5% guard on final days.
  Structural bar checks (OHLC, tick grid, volume) stay in `validate_bar`.
- `packages/domain/src/domain/bar_quality/` - flag rules. Each takes the batch plus a context of
  prior bars (last 60 bars, same minute of the last 20 trading days, open stale run).
- `packages/domain/src/domain/bar_status/` - split in `minute_status.py`, `day_status.py`,
  `market_wide_gap.py`, `known_gaps.py`. Interval arithmetic over ranges, never per-minute loops.

Run 3
- `packages/contracts/src/contracts/bar_store/` - bus messages, error codes; subjects added to
  `contracts/subjects.py`.
- `packages/contracts/src/contracts/bar_files/` - Parquet schemas (bars and the small tables),
  manifest format, and the read-only helper that returns the current file list.
- `services/bar_store/storage/` - lock, generations, manifest switch, rollback on start, retention,
  migrations (`0001_initial`; the storage version is in the manifest).
- `services/bar_store/config.py`, `bar_store.toml`, `logging.py` (JSON lines).

Run 4
- `services/bar_store/fetch_records/`, `corrections/`, `load_log/`, `final_marks/`, `known_gaps/` -
  one folder per small table, written in the same generation as the bars.
- `services/bar_store/batch_write/` - one write queue, storage calls in a worker thread, context
  read for the flag rules, calls `domain` checks and flags.
- `services/bar_store/status_report/` - last `ts` and the report.
- `services/bar_store/bus/` - NATS handlers; `main.py`. A fake bus for tests in `tests/`.
- `services/bar_store/tests/benchmark/` - one year of one contract written in daily batches.

## Contracts
Owner: `packages/contracts`. Every message has `schema_version`; a change to a message bumps it
(current version 2 after `CommitBatch` gained its staged day keys).
- Subjects: `bar_store.write`, `bar_store.mark_final`, `bar_store.batch`, `bar_store.last_ts`,
  `bar_store.status`.
- A batch is one message: one contract, at most 3,000 bars (under the NATS 1 MB default). The caller
  splits longer ranges, usually one trading day per batch. Callers wait up to 30 s for the reply.
- `WriteBars`: contract (symbol, expiry), fetch record (caller, requested start and end, connection
  name, connected before, connected after, complete, fetched_at), `force`, bars (bar v2).
- `WriteResult`: inserted, corrected, unchanged, counts per flag, `calendar_mismatch` list (bar `ts`,
  calendar file and row key), forced, generation.
- `MarkFinal`: contract, trade date, fetch record. Reply: the day's new status.
- `StageBars` / `CommitBatch` on `bar_store.batch`: stages a day's bars for one batch id and commits
  all staged days plus the final marks in one generation, returning one `BatchDayResult` per day;
  a rejected day does not reject the others. `CommitBatch` carries `staged` (the staged day keys) and
  `marks`; an empty staged list commits final marks alone, and a staged list the store cannot match
  rejects the whole batch with `unknown_batch` without storing or marking anything. Staging the same
  batch/contract/day again replaces that day, a retried commit returns the committed result, and an
  expired batch answers `unknown_batch`. Replies are `StageBarsResult` and `CommitBatchResult`.
- `LastTs` request: contract. Reply: `ts` or null.
- `StatusReport` request: contract, first and last trade date, `as_of`. Reply per day: status, kind,
  reason, calendar row when one applies, and minute ranges per minute status.
  A reply stays under 1 MB: the service answers days in date order and stops before the encoded
  reply would pass the cap; a caller whose last answered day is before its `last` asks again from the
  next day (coordinator decision 2026-12-11, no format change).
- Error reply: code and detail. Codes: `live_bar`, `missing_fetch_record`, `wrong_contract`,
  `batch_too_large`, `invalid_bar`, `outside_contract_life`, `final_day_guard`,
  `final_before_close`, `unknown_contract`, `unknown_batch`, `storage_failure`.
- Bar file columns: `symbol`, `expiry`, `trade_date` (date), `ts` (UTC, ns), `open`, `high`, `low`,
  `close`, `volume` (int64), `flags` (list of strings), `written_at`. Hive folders add `symbol` and
  `year`; readers use `hive_partitioning` and `union_by_name`.
- Manifest: JSON with storage version, generation number, and the files of each table.
- Storage version 2 writes one bars file per symbol-year and groups each small table by contract
  (`fetch_records/<symbol>/<expiry>/...`). A commit rewrites only the touched bar groups and
  contract groups; untouched files keep their paths. A version 1 store (one bar file per day, flat
  small tables) migrates to version 2 at startup, compacting its bar files.
- Retention: the files of the last 3 generations are kept. Older files are deleted at each commit;
  a delete that fails (a Windows reader holds the file) is retried at the next commit and at start.
  Readers read the manifest per query and never cache a file list.

## Tests
- AC1-AC5, AC9, AC11 -> `batch_write` tests on the fake bus with a temp data folder.
- AC6 -> crash hook before the manifest switch, restart, compare reads.
- AC7 -> a reader holding a DuckDB connection on the old generation during a commit, on Windows and
  Linux CI; the old file's delete is deferred, not failed.
- AC8 -> two service instances on one folder; a killed first instance, then a new start.
- AC10 -> a session opening 31 December.
- AC12-AC14 -> `domain/bar_quality` and `domain/batch_checks` unit tests, plus one write test per flag
  and per reject.
- AC15, AC19 -> `domain/calendar` and `domain/expiry` tests with fixture tables across the 2026 and
  2027 DST dates, a `holiday_closed` and an `early_close` row, and a third-last-business-day expiry
  next to a holiday.
- AC16 -> a made-up symbol in a test registry, written and reported through the service.
- AC17 -> pytest scan of `domain`, `contracts` and `services/bar_store` sources for registry symbols.
- AC18 -> loader tests with broken files, and a service start that refuses them.
- AC20-AC24 -> `domain/bar_status` unit tests with one fixture per status; query tests, including the
  known-gap record and its fill time.
- AC25 -> `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .`; a test that parses
  the service's log lines as JSON.
- Benchmark (run 4): one contract-year in daily batches under 5 minutes; a one-day batch under 1 s.
  A miss is reported before any Rust decision.

## Risks
- Holiday dates come from CME pages the research could not open. A wrong kind only produces
  `calendar_mismatch` flags or `no_data` on a closed day; the day is irregular either way.
- MES expiry time and MGC last-trade time are unchecked; those contracts' last days report
  `unverified_calendar` until checked.
- A Windows reader that keeps a file open past 3 generations delays its deletion; disk use grows
  only by those files.
- Flags are fixed when a bar is written. A later batch that fills earlier minutes does not recompute
  its neighbours' flags; a correction of the bar itself does.
- New dependencies, pinned: `pyarrow`, `duckdb`, `nats-py` (constitution stack) and `filelock`
  (needs the owner's approval).
