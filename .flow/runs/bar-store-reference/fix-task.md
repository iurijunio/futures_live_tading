# Fix: bar-store-reference review

## Goal
Fix the blocking item of `.flow/runs/bar-store-reference/review-report.md`: holiday kinds that claim
a full closure without a source.

1. In `config/market/holidays/*.toml`, a row is `holiday_closed` only when
   `docs/research/cme-holiday-calendar.md` states there is no session that day for that group.
   Every other holiday row is `early_close`. This makes the Monday holidays (MLK, Presidents,
   Memorial, Labor) `early_close` for metals, and Good Friday `early_close` wherever the research
   does not confirm a closure for that group. Both kinds make the day irregular; `early_close` is the
   safe choice because real bars are then not flagged `calendar_mismatch`.
2. Add a pytest over the real `config/market/` files: every holiday row falls on a weekday (Monday
   to Friday), dates are unique per group, and every year listed stays `complete = false` unless all
   its rows carry a source.
3. Fix any minor item of the review report that touches only files of this task and needs no new
   decision; list the ones you leave and why.

## Files
`config/market/holidays/*.toml`, the reference data tests, and files named by the minor items.

## Limits
- Same limits as `docs/features/004-bar-store/tasks/001-reference-data.md`.
- Do not declare any year complete.

## Done when
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass.
- The report lists each holiday row whose kind changed.
