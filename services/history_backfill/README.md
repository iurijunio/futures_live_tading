# history_backfill

Downloads one-minute history from NinjaTrader through `bridge_client` and writes it to `bar_store`
over NATS. The shared base holds configuration, JSON logging, the store client, the alert publisher
and the retrying day fetcher. `load` drives the initial load; `schedule` drives the after-close and
second runs; `main.py` runs them in one loop; `command.py` runs a manual range.

## Running

Set the bridge token, start NATS and NinjaTrader with the bridge AddOn, then from the repo root:

```sh
NT_BRIDGE_TOKEN=<token> uv run python -m history_backfill.main
```

The token is read only from `NT_BRIDGE_TOKEN`; startup exits with an error if it is missing or a
config or registry value is invalid. Once the initial load is done the loop sleeps to each group's
after-close and second run. A bridge or NATS outage is logged and alerted and the failed run stays
pending; the loop never exits for either. Stop it with Ctrl+C.

## Manual range

The command fetches every trading day in an inclusive range for one registry contract and applies
the same write and final-mark rules as the service. It can run while the service is running. Use
`--force` only when the owner decides a `final_day_guard` refusal must be overridden:

```sh
NT_BRIDGE_TOKEN=<token> uv run python -m history_backfill.command \
  --symbol MNQ --expiry 2026-09 --from 2026-08-03 --to 2026-08-07 [--force]
```

An unknown symbol, an expiry the registry does not generate, or a reversed range prints an error
naming the argument and exits with code 2. A store error, an unreachable bridge or an unreachable
store on any day is logged and alerted; the command finishes the range and exits with code 1. The
exit codes are 0 (every day succeeded), 1 (at least one day failed) and 2 (arguments, config or an
initial dependency connection failed).

## Status dump

`scripts/backfill_status.py` prints one `YYYY-MM-DD <status>` line per stored day from
`bar_store.status`, following paged replies. From PowerShell:

```powershell
$env:NT_BRIDGE_TOKEN = "<token>"
uv run python scripts/backfill_status.py --symbol MNQ --expiry 2026-09 `
  --from 2026-08-03 --to 2026-08-07
```

Add `--nats-url nats://host:4222` for a non-local bus. The script exits 2 with a clear message if
NATS is unreachable.

## Configuration

`services/history_backfill/history_backfill.toml`:

- `bridge.host`, `bridge.port` - TCP endpoint of the NinjaTrader AddOn.
- `bridge.history_timeout` - seconds for one history reply (default 60).
- `store.nats_url`, `store.request_timeout` - bus endpoint and request timeout in seconds.
- `retry.first_wait`, `retry.factor`, `retry.tries` - growing retry waits for a failed range.
- `schedule.after_close_delay_minutes`, `schedule.second_delay_hours` - delays after each calendar
  group's session close; both daily runs are timed from `domain.calendar.session_close`.
- `load.earliest` - optional earliest trade date per symbol; nothing older is asked.

The bridge token is read only from the `NT_BRIDGE_TOKEN` environment variable. The service exits
with an error at startup if it is missing or any config value is invalid.

## Subjects

Store requests use `msgspec` structs from `contracts.bar_store` with `schema_version = 1`.

| Subject | Request | Reply |
|---|---|---|
| `bar_store.write` | `WriteBars` | `WriteResult` |
| `bar_store.mark_final` | `MarkFinal` | `MarkFinalResult` |
| `bar_store.status` | `StatusReport` | `StatusReportResult` |

`bar_store.status` replies stop near 1 MB; the client asks again from the day after the last one
answered. Alerts are `BackfillAlert` messages published on `alerts.history_backfill`, with the same
fields in a JSON log line: `final_day_guard`, `bridge_unreachable`, `store_unreachable`,
`store_error` and `day_not_final` (a closed day still not final after the second run). Store errors
and unexpected reply types are raised to the caller.

## Tests

`uv run pytest` uses `bridge_client.FakeBridge`, a scripted fake bus and an injected clock and sleep:
no NATS server, NinjaTrader or real waiting is needed. `uv run ruff check .` and
`uv run ruff format --check .` enforce style.
