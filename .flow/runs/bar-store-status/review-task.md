# Review: bar-store-status (task 004-status-rules)

Review the uncommitted changes in this checkout (`git diff` plus untracked files) against the task
`docs/features/004-bar-store/tasks/004-status-rules.md` and the spec
`docs/features/004-bar-store/spec.md` (sections "Normal and irregular days" and "Status"). Ignore the
untracked `.flow/` files. Report blocking and minor problems separately, with evidence from commands
you ran; write small repro scripts in the run's temp folder when a rule looks wrong.

Check in particular:
- Each minute and each day gets exactly one status, in the spec's priority order; both tables are
  complete (no status missing, none invented).
- `missing` (minute) only where no complete, connected fetch covered the minute; `no_bar_reported`
  inside such a fetch; `in_progress` for minutes not ended at `as_of`; no minute of an irregular day
  is `missing`.
- Day statuses: `no_data`, `partial`, `complete`, `final`, `final_with_gaps`, `final_no_data`;
  `closed` for `holiday_closed`; `unknown_calendar` for a year not declared complete;
  `unverified_calendar` for the last day of a contract whose expiry time is unchecked.
- Day kind: irregular for `holiday_closed`, `early_close`, or `market_wide_gap` (all symbols of the
  group, using each symbol's contract with the most bars that day, silent >= the group minimum inside
  complete connected fetches); a late open, a shorter run, or one silent symbol stays normal; a group
  with one symbol never gets `market_wide_gap`.
- Final day moving back to `partial`/`complete` after a change or a gap fill; known gaps keep their
  fill time.
- Interval arithmetic, not a loop per minute; the one contract-year timing (0.011 s reported) is
  plausible and measures the real work.
- `domain` pure, no symbol in code, `.flow/code-standards.md`.

Run: `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` (uv may be at
`%APPDATA%/Python/Python313/Scripts/uv.exe`).
