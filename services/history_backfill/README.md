# history_backfill

Downloads one-minute history from NinjaTrader through `bridge_client` and writes it to `bar_store`
over NATS. The shared base holds configuration, JSON logging, the store client, the alert publisher
and the retrying day fetcher. `load` drives the initial load through `day.DayBackfill`; the service
loop, daily runs and manual command are added in later tasks.

## Configuration

`services/history_backfill/history_backfill.toml`:

- `bridge.host`, `bridge.port` - TCP endpoint of the NinjaTrader AddOn.
- `bridge.history_timeout` - seconds for one history reply (default 60).
- `store.nats_url`, `store.request_timeout` - bus endpoint and request timeout in seconds.
- `retry.first_wait`, `retry.factor`, `retry.tries` - growing retry waits for a failed range.
- `schedule.after_close_delay_minutes`, `schedule.second_delay_hours` - delays after a session close.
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
fields in a JSON log line. Store errors and unexpected reply types are raised to the caller.

## Tests

`uv run pytest` uses `bridge_client.FakeBridge`, a scripted fake bus and an injected clock and sleep:
no NATS server, NinjaTrader or real waiting is needed. `uv run ruff check .` and
`uv run ruff format --check .` enforce style.
