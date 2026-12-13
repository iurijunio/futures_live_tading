# Task: alert message and session close

## Goal
Add the `BackfillAlert` message on `alerts.history_backfill` to `contracts` and a pure
`session_close` to `domain`, as in `docs/features/005-history-backfill/plan.md` (Run 1) and the
spec's "Alerts" section, covering the contract part of AC14.

## Files
- `packages/contracts/src/contracts/alerts/` - `messages.py` (`BackfillAlert`, `AlertKind`,
  schema_version 1, encode and decode following `contracts/bar_store/messages.py`).
- `packages/contracts/src/contracts/subjects.py` - `ALERTS_HISTORY_BACKFILL`.
- `packages/contracts/fixtures/alerts/backfill_alert.json`.
- `packages/domain/src/domain/calendar/schedule.py` - `session_close(trade_date, schedule)`.
- Tests mirroring each file under the package `tests/` folders.

## Limits
- Do not change `bar_store` messages, the bridge protocol or any service.
- `domain` reads no files and no clock. No instrument symbol in code outside tests and fixtures.
- No new dependency.

## Done when
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass.
- Tests cover: alert fixture round trip and unknown version rejected; subject value; each
  `AlertKind`; `session_close` on a normal day, an `early_close` row, a day with no session, and on
  both sides of a US DST change.
