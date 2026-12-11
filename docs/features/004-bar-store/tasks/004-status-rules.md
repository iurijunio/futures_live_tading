# Task: minute and day status

## Goal
The status model of the spec's "Normal and irregular days" and "Status" sections is pure code in
`domain`, covering the rule side of AC21-AC24 of `docs/features/004-bar-store/spec.md`.

## Files
- `packages/domain/src/domain/bar_status/` - `minute_status.py`, `day_status.py`,
  `market_wide_gap.py`, `known_gaps.py`. Inputs: stored-bar ranges, fetch coverage, final marks,
  calendar, contract, `as_of`. Interval arithmetic over ranges, never a loop per minute.
- Tests mirroring the folder, with one fixture per minute status and per day status.

## Limits
- No I/O, no clock, no symbol in code. No new dependency.
- Use the calendar and contract objects from task 001; do not re-derive sessions.

## Done when
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass.
- Tests cover every status in both tables and their priority order; `market_wide_gap` at 15 minutes
  in two symbols versus 14 minutes or one symbol; a late open stays normal; an irregular day has no
  `missing` minute; a final day going back to `partial` or `complete` after a change or a gap fill,
  with the fill time kept.
- A status report of one contract-year finishes in under 2 s (print the time in the report).
