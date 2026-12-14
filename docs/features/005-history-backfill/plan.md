# Plan: history-backfill

## Approach
A new asyncio service `services/history_backfill`, shaped like `bar_store` (TOML config, frozen
dataclasses, `log_event` JSON lines, `python -m history_backfill.main`). It talks to the bridge
through `bridge_client.BridgeClient` and to the store through NATS request/reply. Clock, sleep, bus
and bridge are injected, so every test runs with `FakeBridge`, a fake bus and a fake clock.

The unit of work is one contract and one trading day: fetch `[first expected minute, end of last
expected minute)` in UTC, write it in batches of at most 3,000 bars, then decide whether to mark it
final. The initial load, the two daily runs and the manual command all drive this same unit; they
only choose which days to pass to it.

Three runs, one implementer session each:
1. `001-alert-contract`, then `002-service-base`.
2. `007-service-kit` (added after run 1: one home for code services share), then
   `003-day-backfill`, then `004-initial-load`.
3. `005-daily-runs`, then `006-manual-command`.

Progress (2026-12-14): all seven tasks are done and reviewed on `feature/history-backfill`. The flow
allows one implement stage per run, so tasks 003 to 006 each took their own run, plus bugfix runs for
review leftovers; the last fix added `scripts/backfill_status.py`. Left: AC18 by the owner
(`ac18-runbook.md`), then the merge into main.

After run 3 the owner runs the service once against the real NT8 bridge and `bar_store` (AC18);
`docs/features/005-history-backfill/evidence.md` holds the status report it prints.

## Constitution changes (before run 1, owner approves)
- Folder rule, `services/<name>/`: "A service imports `domain` and `contracts`, and `bridge_client`
  when it talks to the bridge; never another service." Today the text allows only `domain` and
  `contracts`.

## Files and modules
Run 1
- `packages/contracts/src/contracts/alerts/` - `messages.py` with `BackfillAlert` (schema_version,
  kind, contract or none, trade_date or none, detail, at) and `AlertKind` (`final_day_guard`,
  `bridge_unreachable`, `store_unreachable`, `store_error`, `day_not_final`); encode and decode as in
  `bar_store/messages.py`. Fixture `fixtures/alerts/backfill_alert.json`.
- `packages/contracts/src/contracts/subjects.py` - `ALERTS_HISTORY_BACKFILL = "alerts.history_backfill"`.
- `packages/domain/src/domain/calendar/schedule.py` - `session_close(trade_date, schedule) -> datetime
  | None` (UTC end of the last expected minute; none on a day with no session). Pure.
- `services/history_backfill/` - `pyproject.toml` (contracts, domain, bridge_client, nats-py pinned as
  in `bar_store`), `history_backfill.toml`, `README.md`, `src/history_backfill/`:
  - `config.py` - sections `[bridge]` (host, port, history_timeout, default 60 s because the AddOn
    waits up to 30 s), `[store]` (nats_url, request_timeout 30 s), `[retry]` (first_wait, factor,
    tries), `[schedule]` (after_close_delay 30 min, second_delay 15 h), `[load]` (earliest date per
    symbol). The bridge token comes from `NT_BRIDGE_TOKEN`.
  - `logging.py` - `log_event`, same format as `bar_store`.
  - `store/` - `StoreClient` over a `Bus` protocol (`request(subject, payload) -> bytes`):
    `write`, `mark_final`, `status` (follows paging until the last requested day); `NatsBus` and the
    alert publisher.
  - `fetch/` - `DayFetcher`: one bridge call per day, retries with growing waits on short, empty,
    `data_disconnected`, `request_timeout`, `request_failed`, `HistoryIncompleteError`,
    `BridgeTimeoutError` and lost connection; returns bars plus a `FetchOutcome` (complete,
    connected, tries used, fetched_at).
- Root `pyproject.toml` and `uv.lock` - add the member.

Run 2
- `src/history_backfill/day/` - `DayBackfill.run(contract, trade_date, force=False)`: fetch, split
  into batches, write with a `FetchRecord`, apply the final rules of the spec, map `StoreError`
  codes to log lines and alerts (`final_day_guard` gets its own alert; no `force` unless passed).
- `src/history_backfill/load/` - `LoadPlanner`: contracts from `generate_contracts`, newest first per
  symbol, days newest first; reads `bar_store.status` to skip final, `closed`, `not_listed`,
  `expired` and `in_progress` days; applies the earliest date and the "whole contract empty" stop.

Run 3
- `src/history_backfill/schedule/` - `DailyPlanner`: for each calendar group, the next close from
  `session_close`, the after-close and second due times, the contracts alive that day; sends
  `day_not_final` when the second run leaves a closed day not final.
- `src/history_backfill/main.py` - service loop: initial load, then wait for the next due time;
  bridge or NATS unreachable logs, alerts and waits for the next run.
- `src/history_backfill/command.py` - `python -m history_backfill.command --symbol --expiry --from
  --to [--force]`, using `DayBackfill`.

## Contracts
- New: `BackfillAlert` on `alerts.history_backfill`, published (no reply), schema_version 1.
- Used unchanged: `WriteBars`, `MarkFinal`, `StatusReport` and their replies; `FetchRecord` with
  `caller = "history_backfill"`. `connected_before` and `connected_after` are true only on a reply
  without error: the AddOn already answers `data_disconnected` when the feed is down before or after
  the request, so the service needs no new bridge call.
- Bridge: `BridgeClient.history(symbol, expiry, start, end)`, end exclusive.

## Tests
- `contracts`: fixture round trip and subject test for the alert, as for `bar_store`.
- `domain`: `session_close` on a normal day, an early close, a day with no session, both DST sides.
- Service tests use `bridge_client.FakeBridge` (real TCP on port 0, `HistoryBehavior` for empty,
  error, missing end, wrong count), a scripted fake store on the fake bus (records requests, answers
  with `contracts` replies and day statuses set by the test), and a fixed or stepped clock. No test
  imports `bar_store`; the real store is exercised by AC18. Market data from a temporary copy of
  `config/market` with test symbols, as `bar_store/tests/support.py` does.
- Each AC maps to at least one test; AC16 is already covered by
  `contracts/tests/reference/test_no_instrument_symbols.py`, which scans `services/`.
- No test waits real seconds: retries use an injected sleep.

## Risks
- The scripted fake store can drift from the real `bar_store` rules (final guard, status paging).
  AC18 on the real store is the check; a mismatch found there becomes a bugfix run.
- The client default `history_timeout` is 5 s; with the provider a day may take longer. The config
  default is 60 s and the real run (AC18) checks it.
- A day whose status is `unknown_calendar` or `unverified_calendar`: the service fetches and writes
  it and tries the final mark; if the store refuses, it is logged, not retried in a loop.
- The AddOn accepts up to 32 sessions (`BridgeServer.cs`, `MaxSessions`), but two clients at once
  never ran on the real NT8. The AC18 run keeps `scripts/check_bridge.py` connected while the
  service fetches, and the evidence records both.
