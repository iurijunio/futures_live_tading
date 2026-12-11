# Fix: bar-store-rules review

## Goal
Fix the two blocking items of `.flow/runs/bar-store-rules/review-report.md` (repro scripts are in
the run's temp folder named in the report).

1. Segments (`domain/bar_quality/context.py`): an `early_close` day is a trading day. Its bars form
   one normal segment, split only by real breaks (weekend, daily break, a `holiday_closed` day, and
   the gap after an early halt until the next open). `outlier` is evaluated inside it as on any day.
2. `volume_spike` (`domain/bar_quality/flags.py`): the same-minute history includes earlier bars of
   the same batch, as `outlier` and `stale` already do, so the 21st day of a backfilled batch can
   spike.
3. Add tests: an early-close day with a real outlier is flagged; a 21-trading-day batch whose last
   day spikes is flagged with an empty context; missing minutes inside a session do not split a
   segment.
4. Mark the 350,000-bar benchmark with a pytest `slow` marker registered in `pyproject.toml`, keep it
   in the default run, and loosen its bound to 30 s while still printing the time.
5. Fix the review's minor items if they touch only this task's files and need no new decision; list
   the ones you leave and why.

## Files
`packages/domain/src/domain/bar_quality/`, `packages/domain/src/domain/batch_checks/`, their tests,
root `pyproject.toml` (marker only).

## Limits
- Same limits as `docs/features/004-bar-store/tasks/003-bar-rules.md`.

## Done when
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass.
- Both repro scripts from the report give the expected result (report their output).
