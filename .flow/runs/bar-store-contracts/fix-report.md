VERDICT: pass
EVIDENCE: `node .flow/lib/cli.mjs check` -> `check ok`; `uv run pytest -q` -> `230 passed in 8.56s`; `uv run ruff check .` -> `All checks passed!`; `uv run ruff format --check .` -> `205 files already formatted`
BLOCKING:
- none
MINOR:
- fixed: packages/contracts/src/contracts/bar_store/messages.py:71 - `StatusDay` now carries an optional `CalendarRow`; the fixture and round-trip test were updated.
- fixed: packages/contracts/src/contracts/bar_files/manifest.py:82 - manifest paths reject absolute, drive-letter, `..` and backslash forms, and resolved paths must stay inside the data folder; every case is tested.
- fixed: packages/contracts/src/contracts/bar_files/parquet.py:9 - `write_parquet` always writes zstd, with a Parquet metadata test.
- fixed: packages/contracts/tests/bar_store/test_messages.py:46 - the 3,000-bar proof uses a 200-character connection name and the largest int64 tick-aligned prices.
- fixed: packages/contracts/tests/bar_store/test_messages.py:85 - decoding an unknown `schema_version` now has a typed-error test.
- fixed: packages/contracts/src/contracts/bar_files/manifest.py:51 - malformed manifest JSON and unknown table keys raise `ManifestError`.
SUGGEST:
- none
