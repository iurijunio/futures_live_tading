# Fix: bar-store-contracts review

## Goal
Fix both blocking items, the suggestion and all four minor items of
`.flow/runs/bar-store-contracts/review-report.md`:

1. `StatusDay` carries the calendar row (file and row key) when one applies, as `WriteResult` does
   (AC13). Update the fixture and tests.
2. Manifest file paths: reject any absolute path, drive-letter path (`C:/x`, `C:x`), `..` segment or
   backslash, on every OS; the resolved path must stay inside the data folder. Test each case.
3. A `write_parquet` helper in `bar_files` that always writes zstd, and a test reading the Parquet
   metadata to assert zstd. The storage engine will use only this helper.
4. The 3,000-bar size test uses a 200-character connection name and the largest realistic prices.
5. A decode test for another `schema_version` raising the typed error.
6. Malformed manifest JSON or an unknown table key raises `ManifestError`.

## Files
`packages/contracts/src/contracts/bar_store/`, `packages/contracts/src/contracts/bar_files/`,
`packages/contracts/fixtures/bar_store/`, their tests.

## Limits
- Same limits as `docs/features/004-bar-store/tasks/005-store-contracts.md`.

## Done when
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass.
