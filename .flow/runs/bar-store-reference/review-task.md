# Review: bar-store-reference (task 001-reference-data)

Review the uncommitted changes in this checkout (`git diff` plus untracked files) against the task
`docs/features/004-bar-store/tasks/001-reference-data.md`, the spec
`docs/features/004-bar-store/spec.md` (sections "No instrument in code", "Calendar", "Normal and
irregular days") and `docs/constitution.md`. Ignore the untracked `.flow/` files. Report blocking
and minor problems separately, with evidence from commands you ran.

Check in particular:
- `domain` reads no files and no clock; no instrument symbol appears in code outside
  `config/market/` and tests; `domain/instruments.py`, `domain/sessions.py`, `contracts/bars.py` and
  `bridge_client` are unchanged.
- Trading day and expected minutes are right across the US DST changes of 2026 and 2027 (18:00 ET =
  22:00 UTC in summer, 23:00 UTC in winter), the Sunday open, the daily break and Saturday.
- Expiry rules: third Friday of the listed months at 09:30 ET for MNQ; MGC third last business day of
  the contract month, skipping holidays from the calendar; an unchecked rule marks the last day
  unverified; a year not declared complete behaves as the spec says.
- The loader names file and row on every error; `config/market/` matches the facts in
  `docs/research/cme-holiday-calendar.md`.
- One folder per subject, files <= 500 lines, functions <= 40 lines, <= 5 parameters, no swallowed
  errors (`.flow/code-standards.md`).
- The one-line change in `docs/research/export-samples-review.md` only removes an absolute path.

Run: `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` (uv may be at
`%APPDATA%/Python/Python313/Scripts/uv.exe`).
