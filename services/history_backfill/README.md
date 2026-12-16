# history_backfill

Downloads one-minute history from NinjaTrader through `bridge_client` and writes it to `bar_store`
over NATS. The shared base holds configuration, JSON logging, the store client, the alert publisher
and the retrying day fetcher. `load` drives the initial load; `schedule` drives the one daily run;
`main.py` runs them in one loop.

## Running

Set the bridge token, start NATS and NinjaTrader with the bridge AddOn, then from the repo root:

```sh
NT_BRIDGE_TOKEN=<token> uv run python -m history_backfill.main
```

The token is read only from `NT_BRIDGE_TOKEN`; startup exits with an error if it is missing or a
config or registry value is invalid. Once the initial load is done the loop sleeps to each group's
daily run, `schedule.update_delay_hours` after its session closes. Stop it with Ctrl+C.

A daily run is the same contract walk as startup, limited to the symbols of the due calendar group.
It asks only closed days the store does not hold as final, so days missed while the service was down
or asleep are caught up; a day whose update delay has not passed is left out. Holes are asked again
once per daily run, while the `source_hole` alert and the per-contract summary appear only at start.
A traded or failed day that is still not final gets a `day_not_final` alert.

## Waiting for dependencies

Before the initial load and before each daily run the service waits until the store answers
`bar_store.status` and the bridge connects and answers a history request. An outage means the
dependency itself does not answer: a missing listener, timeout, `data_disconnected` price feed or
incomplete reply is retried with the `[retry]` waits, with the longest wait repeated until it
answers or `stop` is requested. The same shared wait is used for the store and the bridge. One
`bridge_unreachable` or `store_unreachable` alert is sent per outage; each try logs
`<dependency>_not_answering` and the successful try logs `<dependency>_answering`. A typed
`store_error` reply is reported as `store_error` without waiting or looping; only an unreachable
store waits.

A load interrupted by an outage waits and resumes from what is stored. A daily run that loses a
dependency waits and runs that same due run again, starting at the contract/day that failed and
skipping what that due already settled; holes already asked in that due are not asked again. A due
that arrived while waiting runs right after. When the dependency answers but one range/day keeps
failing, the work resumes once; if the same contract and day fail again without progress, that load
or due run stops with one alert and the next daily run retries the day. Daily runs still go on.

A setup fault (a rejected token, bad protocol version, simulated feed, unknown contract fault or an
unexpected error in our code) stops the wait with one alert but never ends the service: the next
daily run tries once more. A bridge that refuses a new hello because another client is still
connected, or closes the session, is waited out rather than treated as a setup fault. The gate, the
probes and the waits live in `dependency_gate.py`; the shared wait loop lives in
`store/readiness.py`.

## Configuration

`services/history_backfill/history_backfill.toml`:

- `bridge.host`, `bridge.port` - TCP endpoint of the NinjaTrader AddOn.
- `bridge.history_timeout` - seconds for one history reply (default 60).
- `store.nats_url`, `store.request_timeout` - bus endpoint and request timeout in seconds.
- `retry.first_wait`, `retry.factor`, `retry.tries` - growing retry waits for a failed range and
  for waiting on the store or bridge at start and on daily runs.
- `schedule.update_delay_hours` - delay after each calendar group's session close for the one daily
  run (default 15). It is timed from `domain.calendar.session_close`.
- `load.earliest` - optional earliest trade date per symbol; nothing older is asked.

The bridge token is read only from the `NT_BRIDGE_TOKEN` environment variable. The service exits
with an error at startup if it is missing or any config value is invalid.

## Subjects

Store requests use `msgspec` structs from `contracts.bar_store` with `schema_version = 2`.

| Subject | Request | Reply |
|---|---|---|
| `bar_store.write` | `WriteBars` | `WriteResult` |
| `bar_store.mark_final` | `MarkFinal` | `MarkFinalResult` |
| `bar_store.batch` | `StageBars` / `CommitBatch` | `StageBarsResult` / `CommitBatchResult` |
| `bar_store.status` | `StatusReport` | `StatusReportResult` |

One history request (one month) stages its day bars and commits them with the final marks of its
days in one generation; the commit lists the staged day keys (empty for a month with no bars, whose
days become `final_no_data`). Bars after a contract's `last_minute` are left out before writing and
logged once per contract day. A day in an open session that comes back empty while the contract has
bars before or in the same request is asked again on its own; the second answer is stored and logged
as `first_answer_short`, or confirmed empty once with `day_reasked_empty`. If the store answers a
commit with `unknown_batch`, those days stay unstored and the next load asks them again. Bars the
source returns on a day the calendar has no session are not stored and are logged once per contract
and day as `bars_on_closed_day` with count, first and last timestamp.

`bar_store.status` replies stop near 1 MB; the client asks again from the day after the last one
answered. Alerts are `BackfillAlert` messages published on `alerts.history_backfill` (schema version
2), with the same fields in a JSON log line: `final_day_guard`, `bridge_unreachable`,
`store_unreachable`, `store_error`, `day_not_final` (a day still not final after its daily run) and
`source_hole`. Store errors and unexpected reply types are raised to the caller.

## Short days

NinjaTrader downloads history from one of several servers, chosen at each connection, and they do not
hold the same days: the same request answered 122 bars from one and 1,380 from another. A day is short
when it has less than `short_day_ratio` of the bars of the well-traded days around it, in the same
contract. What arrived is stored; each run (the start and each daily run) asks the short days once more,
up to `short_day_tries` times since the service started. Thinly traded contracts and closed holidays are
never short. Early closes are asked too, because a missing one looks the same, but they are not alerted.

An answer with more bars is written; one that makes the day whole replaces stored bars that differ, and
`bar_store` logs each replaced value. Log events: `short_day_asked`, `short_day_filled`. Normal days
still short after the last try go out in one `source_hole` alert per symbol. Gaps smaller than the ratio
are not detected.

## Source holes

A hole is a session day with bars on earlier and later days for the same symbol but no bars on any
contract of that symbol. Days empty on one contract while another contract of the symbol has bars
are normal. `holiday_closed` days are never holes; an `early_close` day with no bars is a hole when
another symbol of the same calendar group has bars that day, and otherwise stays a normal holiday.
The initial load records every symbol's observed bar coverage before checking holes, so the result
is the same whichever symbol is walked first. It logs each hole as `hole_found`, sends one
`source_hole` alert per symbol per start listing its holes as date ranges, and asks each hole again
once, only for the contract or contracts with bars on both sides of the hole.
The daily run asks the still-open holes of its calendar group once more. Bars that arrive are written
and marked final, which logs `hole_filled`; an empty answer leaves the day as it was and does not
repeat the alert. Days already stored as `final_no_data` are included without weakening the
final-day guard for days that hold bars. If the source answers `unknown_contract` for a contract
with no bars, the rest of its expiry stop cycle is marked empty without asking the bridge again, so
later starts stop at the same point instead of asking one older month.

## Tests

`uv run pytest` uses `bridge_client.FakeBridge`, a scripted fake bus and an injected clock and sleep:
no NATS server, NinjaTrader or real waiting is needed. `uv run ruff check .` and
`uv run ruff format --check .` enforce style.
