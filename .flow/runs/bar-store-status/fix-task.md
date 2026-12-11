# Fix: bar-store-status review minors

## Goal
The review passed, but four of its minor items are wrong results. Fix all six items of
`.flow/runs/bar-store-status/review-report.md` (repro scripts are in the run's temp folder):

1. A day in a year not declared complete has status `unknown_calendar` and kind `normal` with no
   reason; irregular reasons are only `holiday_closed`, `early_close`, `market_wide_gap`. Fix it in
   `domain/calendar` (`HolidayTable.irregular_reason`) and `domain/bar_status`.
2. A bar outside the session (for example in the daily break) does not count toward the day's bars
   for `no_data` versus `complete`; it still shows as `bar` with its `calendar_mismatch` flag.
3. A final mark applies only to its own contract and trade date.
4. A known gap is filled only when every minute of it has a bar; `filled_at` is set once, then, and
   never overwritten. A partial fill leaves the remaining minutes as the gap.
5. The unverified-last-day rule exists once and both modules call it.
6. Day priority tests cover every adjacent pair of the spec's day table.

Add a test that reproduces each of items 1-4 before the fix.

## Files
`packages/domain/src/domain/bar_status/`, `packages/domain/src/domain/calendar/holidays.py`, and
their tests.

## Limits
- Same limits as `docs/features/004-bar-store/tasks/004-status-rules.md`.

## Done when
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass.
- The review's repro scripts give the spec's results (report their output).
