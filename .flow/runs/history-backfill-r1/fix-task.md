# Fix: history-backfill run 1

## Goal
Fix the items below from `.flow/runs/history-backfill-r1/review-report.md` in the current checkout.

1. Blocking - `session_close` (`packages/domain/src/domain/calendar/schedule.py:68`) receives the
   day's `HolidayTable` as well as the schedule. `holiday_closed` day: returns `None`. `early_close`
   day: the table holds no hours (bar-store spec, "Calendar"), so it returns the weekly close; the
   docstring says this is a late bound, safe for the final mark because a fetch after it is also
   after the real early close. Day with no session in the weekly schedule: `None`.
2. Blocking - replace the test at `packages/domain/tests/calendar/test_schedule.py:169` with tests
   that pass a `HolidayTable` with a `holiday_closed` row and an `early_close` row into
   `session_close` and assert `None` and the weekly close respectively. Keep the normal-day,
   no-session and DST tests. Update every caller of `session_close`.
3. `services/history_backfill/src/history_backfill/fetch/fetcher.py:76` - clear both connected
   flags on any `BridgeResponseError`; assert it for `data_disconnected`, `request_failed` and
   `request_timeout` in `test_bridge_error_codes_are_retried`.
4. `packages/contracts/src/contracts/alerts/messages.py:32` - drop `AlertKey` and use
   `contracts.bar_store.messages.ContractKey` in `BackfillAlert`; drop the conversion in
   `services/history_backfill/src/history_backfill/store/alerts.py:30`; update the fixture if needed.
5. Delete stale `__pycache__` folders under `packages/contracts/tests/alerts/`.

## Limits
- Do not move `log_event`, `MessageHeader` or `NS_PER_MINUTE`; the owner decides where shared code
  lives.
- Do not commit; do not touch `docs/` or `.flow/` except your report.

## Done when
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass; their output is in
  the report as EVIDENCE, with the names of the new or changed tests per item.
