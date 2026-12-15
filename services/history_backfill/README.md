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
daily run, `schedule.update_delay_hours` after its session closes. A bridge or NATS outage is logged and alerted and the failed run stays
pending; the loop never exits for either. Stop it with Ctrl+C.

## Configuration

`services/history_backfill/history_backfill.toml`:

- `bridge.host`, `bridge.port` - TCP endpoint of the NinjaTrader AddOn.
- `bridge.history_timeout` - seconds for one history reply (default 60).
- `store.nats_url`, `store.request_timeout` - bus endpoint and request timeout in seconds.
- `retry.first_wait`, `retry.factor`, `retry.tries` - growing retry waits for a failed range.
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
