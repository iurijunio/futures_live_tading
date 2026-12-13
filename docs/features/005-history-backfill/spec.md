# Spec: history-backfill

## Why
`bar_store` is ready and empty: nothing feeds it. M1 needs every contract's 1-minute history in the
store, refetched after each session so a closed day is final, with the gaps NinjaTrader cannot fill
recorded instead of hidden. In `dataframe_trading` the capture loop treated a source error and an
empty answer the same way, and a day never captured looked like a holiday.

## What
- A service in `services/history_backfill/` downloads 1-minute history from NinjaTrader through the
  `bridge_client` package (TCP to the bridge) and sends it to `bar_store` over NATS request/reply.
  It is the only caller that marks a day final.
- It keeps no state of its own. On start, and before each run, it asks `bar_store.status` per
  contract what is missing, not final or in progress, following the paging of status replies (ask
  again from the day after the last one answered).
- No code names an instrument. Symbols, their contracts and each contract's first and last trading
  minute come from the registry that `bar_store` already uses.

## Initial load
- Every contract the registry generates is loaded, with raw prices, one contract at a time and
  newest first: the current contracts, then older ones going back in time. Inside a contract, the
  newest trading day goes first.
- Each contract is asked from its first trading minute. An empty day does not stop the walk back.
- A symbol stops going back when one whole contract comes back with no bar on any day (every day
  `final_no_data`). That is taken as the end of what NinjaTrader gives. A configured earliest date
  per symbol is a second floor; past it nothing is asked.
- Bars go to `bar_store.write` in batches of at most 3,000 bars, normally one trading day per batch,
  each with its fetch record (requested range, connection before and after, complete, fetch time).

## Daily routine
- Both runs are timed from the session close of each calendar group, read from the group's schedule
  in the registry. No time of day is fixed in code or tied to an instrument; the delays are
  configuration.
- After-close run: a configured delay after a group's session closes (default 30 minutes), the
  service refetches that trading day for every contract of the group that traded it and marks it
  final.
- Second run: a longer configured delay after the same close (default 15 hours), it refetches that
  day again. Changed bars and filled gaps go to the store, which corrects them; the day is then
  marked final again.
- A day whose session has not closed is never marked final. The service does not fetch the open day.

## Marking final
A day is marked final only when the fetch was made after the day's close, the feed was connected
before and after it, and the reply was complete (the bridge's count matched the bars received).
- No missing minute: `final`.
- Missing minutes after the retries below: marked final anyway; the store records them as known gaps
  (`final_with_gaps`).
- No bar after the retries: marked final; the store records `final_no_data`.
- A day with a market-wide halt and no other hole has no missing minute (the store marks it
  irregular with `market_wide_gap`), so it is marked final like any other day. In a calendar group
  with one symbol the store cannot see a market-wide gap, so a halted day ends as
  `final_with_gaps`.

## Failures
- A short or empty reply, a `data_disconnected`, `request_timeout` or `request_failed` error, or no
  connection to the bridge: the range is retried with growing waits (first wait, factor and number of
  tries are configuration). An empty reply is never taken as proof that nothing traded until the
  tries are used up on a connected, complete fetch.
- A reply from a disconnected or incomplete fetch is never used to mark a day final. Its bars may
  still be written; the day stays `partial` or `no_data` until a good fetch.
- When the bridge or NATS stays unreachable past the tries, the service logs it, sends an alert and
  waits for the next run; it does not exit.
- A `bar_store` error reply (any `StoreError` code) is logged with the contract, day and code, and
  the service moves on to the next day.

## Final-day guard
- When the store refuses a batch on a final day because it changes more than 5% of the day's bars
  (`final_day_guard`), the service logs it, sends an alert and leaves the day as it is. It never
  sends `force` on its own.
- Only the owner forces, through the manual command.

## Manual command
- A command fetches one range for one contract (symbol, expiry, first and last trading day) and runs
  the same write and final-mark rules. With `--force` it sends the batches with `force`.
- It reuses the service code; it does not need the service to be stopped.

## Alerts
- Each alert is a JSON log line and a versioned message on a NATS subject defined in `contracts`
  (`alerts.history_backfill`). Fields: kind, contract (symbol and expiry) or none, trade date or
  none, detail, time.
- Kinds: `final_day_guard`, `bridge_unreachable`, `store_unreachable`, `store_error`,
  `day_not_final` (a closed day still not final after the second run).
- Nothing consumes the alerts yet; a later notifier or the frontend will.

## Risks
- The maximum history NinjaTrader gives per instrument is not known. The only sample: MNQ 09-26 asked
  from 2026-03-01 came back from 2026-03-13 (`docs/research/nt8-probe-results.md`). The stop rule
  above does not depend on that number.
- On the delayed feed, history asked while a live subscription is open can repeat ticks. Only the
  after-close and second fetches mark a day final, so this does not reach a final day.
- Whether the bridge serves this service and a future `live-bars` client at the same time has not
  been checked.
- The bridge's history path does not refuse expired contracts today; the initial load depends on
  that staying so.

## Acceptance criteria
Initial load
- AC1: When the store is empty and the fake bridge has history for two contracts of a symbol, the
  service writes both, the newest contract first and the newest day first inside each, in batches of
  at most 3,000 bars with a fetch record each.
- AC2: When a contract has empty days between days with bars, the service keeps going back past them
  to the contract's first trading minute.
- AC3: When every day of a contract comes back empty after the retries, the service stops going back
  for that symbol and asks nothing for older contracts. When the configured earliest date is reached
  first, nothing older is asked.
- AC4: When the service restarts halfway through the load, it asks `bar_store.status` (paging past
  the 1 MB reply limit) and fetches only the days that are not final, without any file of its own.

Daily routine
- AC5: When the fake clock passes the configured delay after a session close, the service refetches
  that day for each contract that traded it and marks it final with a fetch record made after the
  close.
- AC6: When the fake clock passes the second delay after a close, the service refetches that trading day;
  a changed bar is stored as corrected and the day is marked final again.
- AC7: When a session has not closed, no fetch of that day is marked final.

Final mark and failures
- AC8: When a fetch is complete, connected before and after, and has missing minutes after the
  tries, the day is marked final and the store reports `final_with_gaps`. With no bar at all it
  reports `final_no_data`.
- AC9: When the bridge replies short, empty, `data_disconnected`, `request_timeout` or
  `request_failed`, the service retries with growing waits up to the configured tries, and a
  disconnected or incomplete fetch never leads to a final mark.
- AC10: When the bridge or NATS is unreachable past the tries, the service logs it, sends an alert
  and keeps running; the next run picks up the same days.
- AC11: When the store returns a `StoreError`, the service logs the code with contract and day and
  goes on with the next day.

Guard, command and alerts
- AC12: When the store refuses a batch with `final_day_guard`, the service sends no `force`, logs it,
  sends a `final_day_guard` alert, and the day stays as it was.
- AC13: When the manual command runs for one contract and range, it writes and marks days with the
  same rules; with `--force` the batches carry `force` and the store applies them.
- AC14: When an alert is sent, a message with kind, contract, trade date, detail and time is
  published on `alerts.history_backfill` and decodes with the `contracts` type; a JSON log line
  carries the same fields.
- AC15: When a closed day is still not final after the second run, a `day_not_final` alert is sent.

Proof
- AC16: When a pytest scans `services/history_backfill` for instrument symbols, it finds none outside
  tests.
- AC17: When `uv run pytest` runs on Windows or Linux, the service tests pass with a fake bridge, a
  fake bus and a fake clock, without NATS or NinjaTrader. Logs are JSON lines.
- AC18: When the service runs against the real NT8 bridge and `bar_store` on the owner's machine for
  one recent contract, the store reports its closed days as `final` or `final_with_gaps`, recorded
  as evidence in the report.

## Out of scope
- Continuous series, choosing the contract to follow and rolls: a later feature.
- Live bars, their subscription and stall alerts (`live-bars`).
- Consuming alerts (notifier, frontend).
- Comparing NinjaTrader with external providers.
- Changing `bar_store` or the bridge, other than adding the alert message to `contracts`.
