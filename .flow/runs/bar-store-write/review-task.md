# Review: bar-store-write (task 007-write-path)

Review the uncommitted changes in this checkout (`git diff` plus untracked files) against the task
`docs/features/004-bar-store/tasks/007-write-path.md`, the spec
`docs/features/004-bar-store/spec.md` (AC1-AC5, AC9, AC11-AC14, AC16, AC18), the plan and
`docs/constitution.md`. Ignore the untracked `.flow/` files. Report blocking and minor problems
separately, with evidence from commands you ran; write repro scripts in the run's temp folder.

First priority, the benchmark: the report says one contract-year took 34.6 s, but it used 225 daily
batches of 300 bars (67,500 bars). A real MNQ contract-year is about 250 trading days of ~1,380
minutes (~345,000 bars). Measure whether write time grows with the size already stored (for
example a whole year file rewritten per batch). Run a realistic contract-year (1,380 bars per day,
every trading day of a year) and report the total and the last batches' times. Over 5 minutes, or a
last one-day batch over 1 s, is blocking. Tell what dominates the time.

Then check:
- Every reject leaves files and manifest unchanged; one write queue; storage in a worker thread.
- Resend unchanged is a no-op; a correction logs old and new values and time and recomputes only that
  bar's flags; flag context read from storage (last 60 bars, same minute over 20 trading days, open
  stale run) and passed to `domain`; no rule reimplemented in the service.
- Inserted or corrected bars on a final day set the mark's `changed_at`, including a partial gap fill.
- 5% guard: refused, then forced and logged as forced; gap fills excluded.
- `main.py` refuses to start on a broken reference file; no symbol in code; a made-up symbol works.
- `nats-py` pinned; NATS URL from config (the fixed host/port warning is about the default only).
- `.flow/code-standards.md`.

Run: `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` (uv may be at
`%APPDATA%/Python/Python313/Scripts/uv.exe`).
