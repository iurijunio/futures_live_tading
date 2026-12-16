# Spec: history-backfill

## Why
The owner needs the full 1-minute history of each instrument to run backtests here or on another
platform, and the history must keep growing as each new day closes. `bar_store` holds the bars;
nothing feeds it yet.

## What
A service in `services/history_backfill/` that does two things:
1. **Initial load.** For each symbol, download every bar NinjaTrader has, contract by contract, from
   the newest contract back to the oldest, until NinjaTrader has nothing more.
2. **Daily update.** After each session closes, download that day for every contract that traded it.

The continuous series (which contract to follow, rolls) is a later feature. This one stores raw bars
per contract.

## Rules
- **The data source decides how far back history goes.** No date, start of contract or symbol is
  hard-coded or configured. A contract's history starts at the first bar NinjaTrader returns for it.
  The service asks each contract from far enough back that NinjaTrader, not the request, sets the
  start (the request start is derived from the instrument's own expiry cycle, not a literal).
- A contract is not limited to its expiry month: every day it traded is stored, as NinjaTrader gives
  it. (Fixes the 2026-12-14 real run, where each contract got only about 15 days because the
  registry treated a contract as living only in its expiry month.)
- **Where the initial load stops for a symbol:** after one whole expiry cycle of consecutive expired
  contracts (as many as the instrument's listed months) that NinjaTrader does not know
  (`unknown_contract`) or returns no bars for. The forward walk also continues past one unknown or
  empty contract and stops after the same count, so it still ends. The limit comes from the
  instrument's listed months, never a number in code or config.
- **Waiting for the bridge or the store:** before the initial load and before each daily run the
  service waits until the store answers `bar_store.status` and the bridge connects and answers a
  history request. An outage means the dependency itself does not answer: a missing listener,
  timeout, `data_disconnected` price feed, incomplete reply or store connection/request failure is
  retried without limit using `[retry]` waits (the longest wait repeated). One `bridge_unreachable`
  or `store_unreachable` alert is sent per outage, not one per try; each try is a log line and a log
  line says when the dependency answers again. The service never exits for an outage. A typed
  `store_error` reply is an error, not an outage: it is reported as `store_error` with no wait and no
  loop, and the failed day is left for the next start or daily run.
  A dependency that answers while one range/day keeps failing is not an outage: after the answer
  the work resumes once. If the same contract and day fail again without new progress, the load or
  the due run stops with one alert naming that contract and day, and the next daily run retries that
  day; new progress allows another resume. Daily runs still go on after a load ends this way. A due
  resumed after an outage starts from the contract/day that failed: nothing already settled or
  marked in that due is asked again, and holes already asked in it are not asked again. Any due that
  came while waiting runs right after.
  A setup fault (wrong token, bad protocol version, simulated feed, unknown-contract fault, or an
  unexpected error in our code) stops the wait and is reported with one alert, but never ends the
  service: the next daily run tries once more. A bridge that refuses a new hello because another
  client is still connected, or that closes the session, is an outage to wait out, not a setup fault.
- **When NinjaTrader is down:** after `load.max_bridge_failures` failed requests in a row (missing
  link, timeout, error answer, incomplete reply; a good answer resets the count) the load pauses,
  sends an alert naming contract and day, waits for the bridge to answer and resumes once where it
  stopped. A repeat at the same place without progress stops that load or due run with no second
  alert.
- **Setup fault:** an unknown contract whose days the store already holds bars for is a fault: the
  days stay open and an alert is sent, and older contracts still load. If that contract also trades
  now, its symbol stops and the others go on. An unknown contract trading now with no stored bars
  cannot be told apart from a listed month the source never carries: alert and go on with the
  older contracts of the symbol.
- **A day that failed** is fetched again by the next start or the next daily update. No manual step.
- **A hole at the source:** a day is a hole when the calendar has a session, the symbol has bars on an
  earlier and on a later day, and no contract of the symbol has a bar on that day. A day that is empty
  on one contract while another contract of the symbol has bars is normal. A `holiday_closed` row is
  never a hole. An `early_close` row with no bars is a hole when another symbol of the same calendar
  group has bars that day; with no other symbol of the group trading it stays a normal holiday. The
  rule does not depend on the order the symbols are walked. A hole is asked again once per service start and once
  per daily run, for the contract or contracts that traded most around it (bars on both sides of the
  hole), not for every contract. Days already stored as `final_no_data` are covered without a manual
  step; bars arriving on a hole day are stored and the day becomes final, and the final-day guard for
  days that have bars is not weakened. Each hole is logged as `hole_found` and `hole_filled`.
- **A short day:** NinjaTrader's history servers do not hold the same days, so a day can arrive with only
  part of its bars. A day is short when it has less than `load.short_day_ratio` of the bars of the
  well-traded days around it (at most a week apart) in the same contract; closed holidays and thin
  contracts are never short. What arrived is stored. The start and each daily run ask every short day
  once more, up to `load.short_day_tries` times since the service started. An answer with more bars is
  written; one that makes the day whole also replaces stored bars that differ, past the final-day guard,
  and the store logs each replaced value. Days still short after the last try go out in one
  `source_hole` alert per symbol; early closes are only logged. Smaller gaps are not detected.
- **Daily update timing:** one download per closed session, `schedule.update_delay_hours` after the
  close (owner choice: 15 hours, so NinjaTrader's late corrections are included). Timing comes from
  each calendar group's schedule; nothing fixed in code.
- **Contracts of a daily run:** the same walk the service does at start, limited to the symbols of
  the due calendar group. It covers every contract that trades the day, asks only closed days the
  store does not hold as final (including days missed while the service was down or asleep), and goes
  forward and back over contracts with the same stop rules. A day whose update delay has not passed
  is left out of a daily run. The walk resumes where it stopped after an outage. Holes are asked again
  once per daily run; the `source_hole` alert for holes and the per-contract summary are written only at start.
  A day that traded or failed but is still not final after the run gets a `day_not_final` alert.
- **Final mark:** a day is marked final only after its session closed, from a complete reply with
  the feed connected before and after. Missing minutes are recorded as gaps, not hidden.
- **Final-day guard:** if the store refuses a change to a final day (`final_day_guard`), the service
  sends an alert and leaves the day as it is.
- **Summary:** when the initial load ends or stops, the service logs one line per contract: days,
  bars, first and last day, and how many days are not final.
- The service keeps no state of its own: it asks `bar_store.status` what is missing.

## Alerts
On `alerts.history_backfill` (and as a JSON log line; alert schema version 2): kind, contract or none,
day or none, detail, time. Kinds: `bridge_unreachable`, `store_unreachable`, `store_error`,
`final_day_guard`, `day_not_final`, `source_hole`. One `source_hole` alert per symbol per start lists
its holes as date ranges in `detail`; another lists the days still short after the last try.

## Removed (does not serve the goal)
- The manual range command (`history_backfill.command`, `--from/--to/--force`) and its exit codes.
- `scripts/backfill_status.py`; the summary above replaces it until the api-gateway exists.
- The after-close (30 minutes) download; only the 15-hour download stays.
- Any rule that depends on downloading only part of a contract.

## Acceptance criteria
- AC1: With an empty store and a fake bridge that has bars for three contracts, the initial load
  stores every bar of each contract, including days months before its expiry month, newest contract
  first.
- AC2: When the fake bridge does not know the fourth contract, nothing older is asked for that
  symbol, and other symbols still load.
- AC3: A contract's first stored day is the first day the bridge returned bars for; no configured
  or hard-coded start.
- AC4: With the bridge down, the load pauses after the configured number of failed requests in a
  row, sends one alert naming contract and day, waits for the bridge to answer and resumes from
  what is stored; a daily run interrupted by a down bridge or store waits and reruns the same due.
  A range that keeps failing after the probe answers ends the load or due run with one alert, and
  the next daily run retries the failed day.
- AC5: After a session closes and the configured delay passes, every contract that traded that day
  gets it downloaded and marked final, including later expiries beyond the next one; one download per
  session and contract. Closed days missed since the last stored day are caught up in the same run.
- AC6: A day that failed is fetched again on the next start or daily update.
- AC7: A changed bar on a final day refused by the store raises a `final_day_guard` alert; the day
  is unchanged.
- AC8: The summary line per contract appears when the load ends or stops.
- AC9: `uv run pytest` passes on Windows and Linux with a fake bridge, fake bus and fake clock.
- AC10: Real run on the owner's machine: the full MNQ history NinjaTrader has (the owner's own
  export has every quarterly contract from 06-19 to 12-26, about 4 to 5 MB of 1-minute bars each)
  ends up in `bar_store`, with per-contract day counts in line with that export.
- AC11: A day that arrives short is completed when a later run gets the whole day; one that stays short
  is asked the configured number of times, alerted once and not asked again.

## Out of scope
- Continuous series and rolls (later feature).
- Live bars (`live-bars`).
- Showing progress or alerts on screen (api-gateway and frontend).
