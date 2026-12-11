# Task: bar-store messages, file schemas and manifest

## Goal
Every format the store shares with other processes is defined in `contracts`, as listed in
`plan.md` section "Contracts" of `docs/features/004-bar-store/`.

## Files
- `packages/contracts/src/contracts/bar_store/` - `WriteBars`, `WriteResult`, `MarkFinal`,
  `LastTs`, `StatusReport`, error reply and codes, encode and decode, max 3,000 bars per batch
  (`batch_too_large`).
- `packages/contracts/src/contracts/subjects.py` - the four `bar_store.*` subjects.
- `packages/contracts/src/contracts/bar_files/` - Parquet schemas (bars and the five small tables),
  manifest format, and a read-only helper returning the current file list per table from a data
  folder.
- `packages/contracts/fixtures/bar_store/` - one sample JSON per message.
- `packages/contracts/pyproject.toml` - add `pyarrow` (pinned) if the schemas need it.
- Tests mirroring the folders.

## Limits
- Do not change bar v2 or the bridge protocol.
- No service code in this task.

## Done when
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass.
- Round-trip tests for every message and fixture; a 3,000-bar `WriteBars` encodes under 1 MB and
  3,001 bars is rejected; the helper returns no list (not an empty one) for a missing manifest.
