# Review: bar-store-contracts (task 005-store-contracts)

Review the uncommitted changes in this checkout (`git diff` plus untracked files) against the task
`docs/features/004-bar-store/tasks/005-store-contracts.md`, the "Contracts" section of
`docs/features/004-bar-store/plan.md`, the spec `docs/features/004-bar-store/spec.md` and
`docs/constitution.md`. Ignore the untracked `.flow/` files. Report blocking and minor problems
separately, with evidence from commands you ran.

Check in particular:
- Every message, field and error code listed in the plan exists, each message carries
  `schema_version`, and decode rejects another version with the typed error. `WriteResult` and the
  status report carry the calendar row for `calendar_mismatch` (AC13).
- A 3,000-bar `WriteBars` encodes under 1 MB with realistic values (large prices, long connection
  names); 3,001 bars is `batch_too_large`. Bars inside `WriteBars` are bar v2 and validated with the
  registry.
- Parquet schemas: prices and volume int64, `ts` UTC timestamp in ns, `trade_date` date, `flags` a
  list of strings, zstd; the five small tables have schemas. The manifest has the storage version,
  generation number and files per table.
- The read-only helper returns no list (not an empty list) for a missing manifest, never writes, and
  rejects paths outside the data folder named in the manifest.
- Bar v2 and the bridge protocol are unchanged; no service code; new dependencies pinned and within
  the constitution stack.
- `.flow/code-standards.md`.

Run: `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` (uv may be at
`%APPDATA%/Python/Python313/Scripts/uv.exe`).
