# Review: bar-store-rules (task 003-bar-rules)

Review the uncommitted changes in this checkout (`git diff` plus untracked files) against the task
`docs/features/004-bar-store/tasks/003-bar-rules.md` and the spec
`docs/features/004-bar-store/spec.md` (sections "Write rules", "Checks", "No instrument in code").
Ignore the untracked `.flow/` files. Report blocking and minor problems separately, with evidence
from commands you ran.

Check in particular:
- Every reject rule and every flag of the spec exists exactly once, in `domain/batch_checks` or
  `domain/bar_quality`; structural checks (OHLC, tick grid, volume sign) are not copied from
  `contracts.validate_bar`.
- `outlier`: compares with the previous bar of the same segment; a weekend, daily break or holiday
  splits a segment, missing minutes do not; the first bar of a segment is never compared. Thresholds
  (10x median of last 60 bars; volume spike 10x median of same minute over 20 trading days; stale 5
  minutes with volume > 0) come from the registry, not constants in code.
- `suspect` (volume 0 with O/H/L/C not all equal) and `zero_volume` are distinct; `calendar_mismatch`
  names the calendar file and row.
- 5% guard: counts changed bars only (gap fills excluded), applies only to final days, `force`
  bypasses it. Final mark rejected when fetched before the day's close.
- A stale run that started in the context continues into the batch.
- `domain` has no I/O and no clock; no instrument symbol in code.
- The benchmark test does not make the normal suite slow or flaky on a slower CI machine (it should
  print the time, and its bound should be loose or marked).
- Code standard: `.flow/code-standards.md`.

Run: `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` (uv may be at
`%APPDATA%/Python/Python313/Scripts/uv.exe`).
