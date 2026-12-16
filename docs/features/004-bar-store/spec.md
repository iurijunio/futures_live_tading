# Spec: bar-store

## Why
Backtests and strategies trust the stored 1-minute bars. Today nothing keeps them: no single writer,
no check that a day is complete, and no record of what changed. In `dataframe_trading` a day never
captured looked like a holiday, and a timezone bug destroyed 77,202 candles without anyone noticing.
Every later feature reads this base, so a wrong or unexplained minute here spreads everywhere.

The owner does not research strategies on holidays, early closes or halted sessions. The store's job
for those days is to mark them so backtests can leave them out, not to model their exact hours.

## What
- A service in `services/bar_store/` is the only process that writes bar files. A second instance on
  the same data folder refuses to start.
- Callers send batches of bars over NATS request/reply and get back what happened to each batch.
  `history-backfill` is the first caller.
- Readers query the bars with DuckDB through a manifest, so they never see a half-written batch.
- The service answers, per contract, the last stored `ts` and the status report of a range of
  trading days.
- Market data is the same for every account and strategy: one copy per contract. No key, column or
  message of this feature carries an account.

## No instrument in code
- No code path names an instrument (`if symbol == "MNQ"` is forbidden), here or in any later feature.
- One registry, kept as a data file, describes each instrument: tick size, point value, calendar
  group, listed months, expiry rule and the thresholds of the quality checks. It replaces the
  `INSTRUMENTS` dict in `domain/instruments.py`; `validate_bar` in `contracts` receives the registry
  instead of importing the dict. This migration is part of this feature.
- Expiry rules are a few named functions in `domain` that take the calendar as an argument (third
  Friday; third last business day). Contracts are generated from the listed months and the rule, each
  with its first and last trading minute. Each rule in the registry says whether its time was checked
  against CME.
- Each calendar group has its weekly schedule as data: open and close weekday and time, and the daily
  break. `trading_day()` in `domain/sessions.py` receives the schedule instead of fixed hours. MNQ and
  MES use the equity index group, MGC the metals group. All three trade Sunday to Friday, 18:00 to
  17:00 ET, with a 60-minute break; the 2026 move to 24/7 covered 1-ounce gold, not MGC
  (`docs/research/cme-holiday-calendar.md`).
- Adding a CME product with an existing calendar group and expiry rule touches only data.
- `domain` stays pure: the service reads the registry and calendar files and passes them in. The
  current time is a parameter. A registry or calendar file with an error stops the service at start,
  naming the file and row.

## Calendar
- Per calendar group, a table checked into the repo lists the dates that are not normal trading days,
  each with its kind and source URL: `holiday_closed` (no session) or `early_close`. It holds no
  hours. A late open is treated as a normal day.
- Each year in the table is declared complete or not. A year is complete when it lists every date
  of the US exchange holiday rules plus the known extraordinary closures; rows are not checked one by
  one against CME (owner decision). An unknown extraordinary closure still shows as
  `market_wide_gap`. A day in a year not declared complete has an unknown calendar.
- No calendar library at runtime; a script in `scripts/` may draft rows.

## Normal and irregular days
- Each trading day of each calendar group is `normal` or `irregular`, with a reason:
  - `holiday_closed` or `early_close`: from the calendar table.
  - `market_wide_gap`: inside fetches that were complete and connected, every symbol of the group
    has no bar in the same run of at least 15 consecutive minutes (configurable per group). For each
    symbol the store uses the contract with the most stored bars that day. Groups with one symbol
    cannot get this reason.
- A short quiet run, a missing minute of our own download, or a late open never makes a day
  irregular.
- A bar that falls where the calendar expects no trading is stored, flagged `calendar_mismatch`, and
  the report names the calendar row involved. It does not change the day's kind.
- Holes are evaluated only on normal days. Backtests keep normal days whose status is `complete` or
  `final`.

## Storage
- Bars live in Parquet (zstd) under `symbol=<S>/year=<YYYY>/`, where the year is that of the trading
  day, not of `ts`. A session that opens on 31 December belongs to the next year. Each row has
  `trade_date`. Prices and volume are int64.
- A row is identified by symbol, expiry and `ts`. Contracts of a symbol share the folder and differ by
  `expiry`. Contracts are never stitched in storage.
- Each write produces new files and a new manifest generation that lists the current files. Readers
  read the manifest first and then only the files it lists, so a commit is seen whole or not at all.
  Old files are removed only when no generation in use lists them. A small read-only helper outside
  the service gives readers the current file list.
- Estimate: about 5 MB per contract per year. With the contracts `history-backfill` keeps, 15 years of
  10 symbols should take 1 to 3 GB.
- Separate small tables hold the fetch records, the corrections log, the load log, the final marks and
  the known gaps (contract, range, when recorded, when filled). They are grouped by contract, like
  the bars by symbol and year, so a commit rewrites only the groups it touches. A store written by
  the earlier one-file-per-day layout migrates at startup without a manual step.

## Contracts and platform
- The batch, its reply, the staged request batch (`StageBars` / `CommitBatch`), the last-`ts`
  query, the status report query and their subjects are defined in `packages/contracts`, each
  message with `schema_version`; the current bar-store message version is 2. `CommitBatch` carries
  the staged day keys so a batch with no bars can commit marks alone and a batch with missing staged
  days is rejected whole with `unknown_batch`.
- The single-instance lock and the file replacement work on Windows and Linux with no OS-specific
  code. A lock left by a crashed process does not block the next start.
- Logs are JSON lines on stdout.

## Write rules
- Only bars with `source = history` are stored. A live bar is rejected with a typed error.
- A batch names one contract and carries its fetch record: caller, requested range, provider
  connection name, connection state before and after the fetch, whether the reply was complete, and
  when it was fetched. A batch without it, or with a bar of another contract, is rejected.
- A batch is all or nothing, also when it spans several files. Every bar is validated first; a new
  manifest generation commits all files at once. On start, files of an uncommitted batch are deleted.
- The same bar written twice leaves one row and counts as unchanged, so a caller that lost a reply
  can resend. Re-staging a batch day replaces its staged bars; committing an already committed batch
  returns its result without another commit, and an expired or unknown batch returns `unknown_batch`.
- A bar whose values differ from the stored one replaces it and gets the `corrected` flag. The old
  and new values go to the corrections log with the time of the change.
- A caller marks a day final with a fetch made after the day closed; a final mark whose fetch time is
  before the close is rejected.
- On a day already marked final, a batch that changes more than 5% of the stored bars of that day is
  refused and logged, and the day stays as it was. New bars filling gaps do not count toward the 5%.
  A batch with `force` set applies it and is logged as forced. Days not final have no such limit.
- Every batch is logged: caller, contract, range, counts (inserted, corrected, unchanged, flagged),
  first and last bar of each session, forced or not, and duration.
- The last stored `ts` is the history cursor. It can lag the market by a day; resuming live bars is a
  `live-bars` concern.

## Checks
Rejected (the whole batch fails, and the reply names the bar and the check):
- incoherent OHLC, price off the tick grid, negative volume;
- `ts` not on a whole minute, or duplicated inside the batch;
- `ts` before the contract's first or after its last trading minute.

Stored with a flag in the `flags` column:
- `zero_volume`: volume is 0.
- `suspect`: volume is 0 but open, high, low and close are not all equal.
- `outlier`: range, or gap from the previous bar of the same segment, above 10 times the median of
  the last 60 bars of that contract. A segment is a run of bars not split by a weekend, daily break or
  holiday; missing minutes do not split it. The first bar of a segment is not compared.
- `volume_spike`: volume above 10 times the median volume of the same minute of day over the last 20
  trading days of that contract.
- `stale`: the same OHLC and volume repeated over 5 or more consecutive minutes with volume above 0.
- `calendar_mismatch`: the bar falls where the calendar expects no trading.
- `corrected`: replaced at least once.

The numbers above are the registry defaults, set per instrument. The NinjaTrader empty-price value is
dropped by the bridge before it reaches the store (`nt-bridge`). A missing minute never becomes a row.

## Status
The report is per contract and range of trading days. Each minute and each trading day has exactly
one status; the first match in the order below wins. The current time is passed in.

Per minute:
| Status | Meaning |
|---|---|
| `bar` | A stored bar exists. Its flags are separate. |
| `expired` | After the contract's last trading minute. |
| `unknown_calendar` | The year is not declared complete in the calendar table. |
| `unverified_calendar` | The contract's last trading day, when its expiry time was not checked against CME. |
| `outside_session` | The calendar expects no trading: `weekend`, `daily_break` or `holiday_closed`. |
| `irregular_day` | The day is irregular; its minutes are not evaluated. |
| `in_progress` | The minute has not ended at the time passed in. |
| `no_bar_reported` | A complete fetch made while connected covered the minute and returned no bar. Usually no trades. |
| `missing` | No complete, connected fetch covered the minute. The only status that means a hole. |

Per trading day:
| Status | Meaning |
|---|---|
| `expired` | The whole day is after the contract's last trading minute. |
| `unknown_calendar` / `unverified_calendar` | As per minute. No holes are claimed. |
| `closed` | `holiday_closed`: no session. |
| `in_progress` | The session has not closed at the time passed in. |
| `no_data` | No stored bar, not final. |
| `partial` | Some bars and at least one `missing` minute, not final. |
| `complete` | Some bars and no `missing` minute, not final. |
| `final` | Marked final, no `missing` minute. |
| `final_with_gaps` | Marked final, with `missing` minutes; they are recorded as known gaps. |
| `final_no_data` | Marked final, no bar at all. |

- Each day in the report also carries its kind (`normal` or `irregular`) and the reason. On an
  irregular day no minute is `missing`, so its status is `no_data`, `complete` or a final one.
- Only the caller marks a day final (`history-backfill`). The store never infers it.
- A changed bar, or a bar that fills a known gap, on a final day takes the day back to `partial` or
  `complete` until a new final mark. The filled known gap keeps its record with the time it was
  filled.

## Why live bars are not stored
On the free NinjaTrader license the feed is delayed. Measured on 2026-12-10, a live bar carried about
15% of the volume that history reports for the same minute, with prices a few ticks off. History
fetched after the day closes is the only source treated as final, on SIM and on real accounts alike.
Trading SIM on this feed proves that services, orders and risk limits work, not that a strategy
performs as in its backtest; that needs a real-time feed and the live versus history comparison run
again on it.

The base also has one provider only. Outside roll windows, LondonStrategyEdge MNQ matched NinjaTrader
on all of OHLCV in 0.28% of 2.4 million minutes, with prices 1 to 2 ticks apart in 82% and volume
1.37 times lower (`docs/research/export-samples-review.md`).

## Acceptance criteria
Writing
- AC1: When a batch of valid history bars is sent, the store writes them and replies with the counts
  of inserted, corrected, unchanged and flagged bars.
- AC2: When the same batch is sent twice, the second reply shows every bar unchanged and the files
  hold one row per bar.
- AC3: When a stored bar arrives with different values, the new values replace the old ones, the bar
  carries `corrected`, and the corrections log holds both versions and the time of the change.
- AC4: When any bar in a batch fails a rejecting check, the reply is a typed error naming the bar and
  the check, and no file or manifest changes.
- AC5: When a live bar, a batch without its fetch record, or a bar of another contract is sent, the
  reply is a typed error and nothing is written.
- AC6: When a batch spans two years and the process dies before the new manifest generation is
  written (a test hook simulates it), the restarted store deletes the uncommitted files and readers
  see the data as before.
- AC7: When a reader holds the current generation open in DuckDB, on Windows and on Linux, while a
  batch commits, the commit succeeds and the reader sees only the old data; a new read sees only the
  new data.
- AC8: When a second instance starts on the same data folder, it exits with an error and the first
  keeps running. When the first instance was killed, a new one starts.
- AC9: When a batch would change more than 5% of the stored bars of a final day, it is refused,
  logged, and the day is unchanged. The same batch with `force` is applied and logged as forced. A
  batch that only fills gaps on a final day is applied.
- AC10: When a session opens on 31 December, its bars are stored in the next year's file with that
  `trade_date`.
- AC11: When a final mark comes with a fetch time before the day's close, it is rejected.

Checks
- AC12: When bars match the zero-volume, suspect, outlier, volume-spike or stale rules with the
  registry defaults, they are stored with the matching flag, and the reply and load log report them.
  The first bar after a weekend or holiday is not flagged as an outlier because of the gap.
- AC13: When a bar falls where the calendar expects no trading, it is stored with
  `calendar_mismatch` and the report names the calendar row.
- AC14: When a bar falls outside its contract's life, the batch is rejected and the reply names the
  contract and its first or last trading minute.

Calendar and registry
- AC15: When asked for the trading day and expected minutes of a date, the calendar answers for each
  calendar group, across the US daylight saving changes of 2026 and 2027 (the 18:00 ET open is
  22:00 UTC in summer and 23:00 UTC in winter), and for a `holiday_closed` and an `early_close` row.
- AC16: When a test adds a new symbol to the registry with an existing group and expiry rule, the
  store accepts its bars and reports its status without code changes.
- AC17: When a pytest scans the code of `domain`, `contracts` and `services/bar_store` for instrument
  symbols, it finds them only in the registry data and its tests.
- AC18: When the registry or calendar file has an invalid row, the service refuses to start and names
  the file and row.
- AC19: When contracts are generated for a symbol, each has its first and last trading minute from
  the listed months and the expiry rule, including a third-last-business-day expiry next to a holiday.

Status and queries
- AC20: When asked for the last stored `ts` of a contract, the store returns it, or none.
- AC21: When asked for the status report of a contract and range, the store returns each day's
  status, kind and reason, and for each day the minute ranges per minute status. Test fixtures cover
  every minute and day status in the tables above.
- AC22: When two symbols of a calendar group both have no bar for 15 consecutive minutes inside
  complete, connected fetches, the day is irregular with `market_wide_gap`. A shorter run, or a run
  missing in only one symbol, leaves the day normal.
- AC23: When a day is marked final, its status becomes `final`, `final_with_gaps` or
  `final_no_data`, and its holes are recorded as known gaps. A later changed bar takes it back to
  `partial` or `complete`; a later bar that fills a known gap does too and records the fill time.
- AC24: When the report covers a year not declared complete, or the last day of a contract whose
  expiry time is unchecked, those days are `unknown_calendar` or `unverified_calendar` and no holes
  are claimed.

Proof
- AC25: When `uv run pytest` runs on Windows or Linux, the store tests pass without NATS running
  (fake bus) and without NinjaTrader. Logs are JSON lines.

## Out of scope
- Downloading bars, choosing the contract to follow, rolls and continuous series (`history-backfill`).
- Publishing live bars, resuming them and alerting on a stalled feed (`live-bars`).
- Not trading live on irregular days (`strategy-runner` may use the same day kind).
- Storing live bars, settlement prices, ticks, other timeframes and resampling.
- Exact hours of holidays, early closes and late opens; a table of halts and outages entered by hand.
- Comparing the base with external providers, reports of correction churn and day-over-day volume.
- A query API beyond last `ts` and the status report: readers use DuckDB through the manifest.
