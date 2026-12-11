# Task: write path on NATS

## Goal
The service stores batches and final marks received over NATS, covering AC1-AC5, AC9, AC11-AC14,
AC16 and AC18 of `docs/features/004-bar-store/spec.md`.

## Files
- `services/bar_store/src/bar_store/fetch_records/`, `corrections/`, `load_log/`, `final_marks/`,
  `known_gaps/` - one folder per small table, written in the same generation as the bars.
- `services/bar_store/src/bar_store/batch_write/` - one write queue, storage calls in a worker
  thread, reads the flag context (last 60 bars, same minute of 20 trading days, open stale run),
  calls `contracts.validate_bar`, `domain.batch_checks` and `domain.bar_quality`.
- `services/bar_store/src/bar_store/bus/` - handlers for `bar_store.write` and
  `bar_store.mark_final`; `main.py` loads config and reference data and refuses to start on errors.
- `services/bar_store/pyproject.toml` - add `nats-py` (pinned).
- `services/bar_store/tests/` - a fake bus, write tests, and `benchmark/`.

## Limits
- Rules live in `domain`; do not reimplement any check or flag here.
- Flags are fixed at write time; a bar's own correction recomputes its flags.
- Any inserted or corrected bar on a day with a final mark sets the mark's `changed_at`, so the day
  reopens (`domain.bar_status` reads it); this includes a bar that fills only part of a known gap.

## Done when
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass.
- Tests on the fake bus cover: insert, resend unchanged, correction with the log entry and time,
  each reject leaving files and manifest unchanged, live bar and missing fetch record, each flag
  with `calendar_mismatch` naming the row, 5% guard refused then forced and logged as forced, a
  gap fill on a final day applied, a final mark fetched before close rejected, a made-up symbol from
  a test registry stored without code change, a broken reference file stopping the start.
- Benchmark: one contract-year in daily batches under 5 minutes, a one-day batch under 1 s (print
  both times in the report).
