# Spec: bar-store

## Why
Backtests and strategies trust the stored 1-minute bars. Today nothing keeps them: no single writer,
no check that a day is complete, and no record of what changed. In `dataframe_trading` a day never
captured looked like a holiday, and a timezone bug destroyed 77,202 candles without anyone noticing.
Every later feature reads this base, so a wrong or unexplained minute here spreads everywhere.

## What
- A service in `services/bar_store/` is the only process that writes bar files. A second instance on
  the same data folder refuses to start.
- Callers send batches of bars over NATS request/reply and get back what happened to each batch.
  `history-backfill` is the first caller.
- Readers query the files with DuckDB and never see a half-written batch.
- The service answers, per contract, the last stored `ts` (the "since" a bridge client needs after a
  restart) and the status report of any range of trading days.
- Market data is the same for every account and strategy: one copy per contract, whatever the
  number of accounts, portfolios or strategies reading it.

## No instrument in code
- No code path names an instrument (`if symbol == "MNQ"` is forbidden), here or in any later feature.
- One registry, kept as data, describes each instrument: tick size, point value, calendar group,
  expiry rule, and the thresholds of the quality checks. Adding a CME product with an existing
  calendar group and expiry rule touches only data.
- Expiry rules are few named functions in `domain` (for example third Friday). The registry maps a
  symbol to a rule and gives each contract its first and last trading minute.
- Each calendar group has its weekly schedule as data: open and close weekday and time, and the daily
  break. The CME equity hours now fixed in `domain/sessions.py` move to this data. MNQ and MES use the
  equity index group, MGC the metals group. Whether MGC trades 24/7 since CME's 2026 change is checked
  against CME before its group is written.
- Holidays, early closes and late opens come from a table per calendar group, checked into the repo.
  Each row has its source URL and whether it was checked against the CME notice. No calendar library
  at runtime; a script in `scripts/` may draft rows (`docs/research/cme-holiday-calendar.md`).
- `domain` stays pure: the service reads the registry and the tables and passes them in. Code that
  needs the time (for `in_progress`) gets it as a parameter.
- Tests name calendar groups, not symbols, except in the registry lookup.

## Storage
- Bars live in Parquet under `symbol=<S>/year=<YYYY>/`, where the year is the year of the trading day,
  not of `ts`. A night session that starts on 31 December belongs to the next year's file. Each row
  has `trade_date`.
- A row is identified by symbol, expiry and `ts`. Contracts of the same symbol share the folder and
  differ by `expiry`, so two contracts can hold the same minute during a roll. Contracts are never
  stitched in storage.
- One file per symbol and year, rewritten whole on each write. Estimate: 3 to 5 MB per contract-year,
  under 1 GB for 15 years of 10 symbols.
- Small separate tables hold the fetch coverage, the corrections log, the load log and the day status.

## Write rules
- Only bars with `source = history` are stored. A live bar is rejected with a typed error.
- A batch carries its fetch record: caller, contract, requested range, provider connection name,
  connection state before and after the fetch, and whether the reply was complete. A batch without
  it is rejected.
- A batch is all or nothing, also when it spans several files. Every bar is validated first; then the
  files are written to temporary names and a commit record makes them visible together. On startup,
  a batch without its commit record is rolled back.
- The same bar written twice leaves one row and counts as unchanged.
- A bar whose values differ from the stored one replaces it and gets the `corrected` flag. The old
  and new values go to the corrections log with the time of the change.
- A batch that would change more than 5% of the bars of a day already marked final is refused and
  logged; the day stays as it was. A command forces the rewrite when the change is legitimate. Days
  not final have no such limit.
- Every batch is logged: caller, contract, range, counts (inserted, corrected, unchanged, flagged),
  first and last bar of each session, and duration.

## Checks
Rejected (the whole batch fails, and the reply names the bar and the check):
- incoherent OHLC, price off the tick grid, non-finite price, negative volume;
- `ts` not on a whole minute, or duplicated inside the batch;
- `ts` outside the session the calendar expects for its day, naming the calendar row involved;
- `ts` before the contract's first or after its last trading minute.

Stored with a flag in the `flags` column:
- `zero_volume`: volume is 0.
- `suspect`: volume is 0 but open, high, low and close are not all equal.
- `outlier`: range, or gap from the previous bar of the same session segment, above a multiple of the
  recent median for that contract. The first bar after a break, weekend or holiday is not compared
  with the bar before it.
- `volume_spike`: volume above a multiple of the median of the same minute of day for that contract.
- `stale`: the same OHLC and volume repeated over several consecutive minutes with volume above 0.
- `corrected`: replaced at least once.

Multipliers and counts come from the registry. A missing minute never becomes a row.

## Status
Each expected minute and each trading day of each contract has exactly one status. The first match
in the order below wins.

Per minute:
| Status | Meaning |
|---|---|
| `bar` | A stored bar exists. Its flags are separate. |
| `not_listed` | Before the contract's first trading minute. |
| `expired` | After the contract's last trading minute. |
| `unknown_calendar` | The day is outside the years the holiday table covers. |
| `unverified_calendar` | The day's holiday row was not checked against CME. |
| `outside_session` | The calendar expects no trading, with a reason: `weekend`, `daily_break`, `holiday_closed`, `after_early_close`, `before_late_open`. |
| `market_wide_gap` | No bar in this minute for the most traded contract of every symbol of the group, inside complete fetches. Usually a halt or an exchange outage. Needs at least two symbols in the group. |
| `no_bar_reported` | A complete fetch made while connected covered the minute and returned no bar. Usually a minute with no trades. |
| `missing` | No complete, connected fetch covered the minute. This is the only status that means a hole. |

Per trading day:
| Status | Meaning |
|---|---|
| `not_listed` / `expired` | The whole day is outside the contract's life. |
| `unknown_calendar` / `unverified_calendar` | As per minute; no holes are claimed. |
| `closed` | The calendar expects no session that day. |
| `in_progress` | The session has not closed at the time passed in. |
| `missing` | Session expected, no stored bar, not final. |
| `partial` | Some bars and at least one `missing` minute, not final. |
| `complete` | No `missing` minute, not final. |
| `final` | The caller recorded the fetch made after the day closed, and no minute is `missing`. |
| `final_with_gaps` | Same, with `missing` minutes; they stay recorded as known gaps. |
| `final_no_data` | Same, and no bar at all. |

- Only the caller sets final (`history-backfill`, after its fetch the day after). The store never
  infers it.
- A changed bar, or a bar that fills a known gap, on a final day takes the day back to `complete` or
  `partial` until a new final fetch is recorded. Known gaps keep their history.

## Why live bars are not stored
On the free NinjaTrader license the feed is delayed. Measured on 2026-12-10, a live bar carried about
15% of the volume that history reports for the same minute, with prices a few ticks off. History
fetched after the day closes is complete, so the stored base comes only from it, on SIM and on real
accounts alike. Trading SIM on this feed proves that services, orders and risk limits work, not that
a strategy performs as in its backtest; that needs a real-time feed and the live versus history
comparison run again on it.

The base also has one provider only. LondonStrategyEdge MNQ matched NinjaTrader on all of OHLCV in
0.28% of 2.6 million minutes, with prices 1 to 2 ticks apart in 82% and volume 1.37 times lower
(`docs/research/export-samples-review.md`).

## Acceptance criteria
Writing
- AC1: When a batch of valid history bars is sent, the store writes them and replies with the counts
  of inserted, corrected, unchanged and flagged bars.
- AC2: When the same batch is sent twice, the second reply shows every bar unchanged and the files
  hold one row per bar.
- AC3: When a stored bar arrives with different values, the new values replace the old ones, the bar
  carries `corrected`, and the corrections log holds both versions.
- AC4: When any bar in a batch fails a check, the reply is a typed error naming the bar and the
  check, and no file changes.
- AC5: When a live bar, or a batch without its fetch record, is sent, the reply is a typed error and
  nothing is written.
- AC6: When a batch spans two files and the process dies before the commit record (simulated crash),
  the restarted store rolls it back and both files read as before, in DuckDB too.
- AC7: When a reader has a file open in DuckDB on Windows while a batch commits, the batch succeeds
  and the reader sees either the old or the new data, never an error or a mix.
- AC8: When a second instance starts on the same data folder, it exits with an error and the first
  keeps running.
- AC9: When a batch would change more than 5% of the bars of a final day, it is refused, logged, and
  the day is unchanged. The force command then applies it.
- AC10: When a bar's trading day falls in the next calendar year (a session opening on 31 December),
  it is stored in the next year's file with that `trade_date`.

Checks
- AC11: When bars are zero volume, suspect, outliers, volume spikes or stale, they are stored with
  the matching flag and the reply and load log report them. The first bar after a weekend or holiday
  is not flagged as an outlier because of the gap.
- AC12: When a bar falls outside its session or outside its contract's life, the batch is rejected
  and the reply names the calendar row or the contract.

Calendar and registry
- AC13: When the calendar is asked for the expected minutes of a day, it returns the right minutes
  for a normal day, a holiday with no session, an early close and a late open, in each calendar group,
  across the US daylight saving changes of 2026 and 2027 (18:00 ET opens at 22:00 UTC in summer and
  23:00 UTC in winter). It covers at least one day where the equity index and metals groups differ.
- AC14: When a test adds a new symbol to the registry with an existing group and expiry rule, the
  store accepts its bars and reports its status without any code change.
- AC15: When a search of the service and domain code for instrument symbols runs, it finds them only
  in the registry data and its tests.

Status and queries
- AC16: When asked for the last stored `ts` of a contract, the store returns it, or none.
- AC17: When asked for the status report of a range, the store returns each day's status and, for
  each day, the ranges of minutes per minute status. It covers every status in the two tables above.
- AC18: When the same minute has no bar in MNQ and MES inside complete fetches, the report shows it
  as `market_wide_gap`; when only one of them lacks it, `no_bar_reported`.
- AC19: When a day is marked final, its status becomes `final`, `final_with_gaps` or `final_no_data`.
  A later changed bar on that day takes it back to `complete` or `partial`.
- AC20: When the report covers a day outside the holiday table's years, or on an unchecked row, that
  day is `unknown_calendar` or `unverified_calendar` and no holes are claimed.

Proof
- AC21: When `uv run pytest` runs on Windows or Linux, the store tests pass without NATS running
  (fake bus) and without NinjaTrader.

## Out of scope
- Downloading bars, choosing the contract to follow, rolls and continuous series (`history-backfill`).
- Publishing live bars and alerting on a stalled feed (`live-bars`).
- Storing live bars, settlement prices, ticks, other timeframes and resampling.
- A table of halts and outages entered by hand.
- Comparing the base with external providers.
- A query API beyond last `ts` and the status report: readers use DuckDB on the files.
