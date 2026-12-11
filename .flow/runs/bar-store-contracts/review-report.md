VERDICT: fail
EVIDENCE: `uv run pytest -q` -> "220 passed in 8.72s"; `uv run ruff check .` -> "All checks passed!"; `uv run ruff format --check .` -> "204 files already formatted"; `node .flow/lib/cli.mjs check` -> "check ok"; probe: 3000-bar WriteBars with a 200-char connection name encodes to 516,706 bytes (<1 MB), 3001 bars -> BatchTooLargeError `batch_too_large`, decoding schema_version 2 -> UnknownStoreVersionError 2, StatusDay fields = trade_date, status, kind, reason, minutes.
BLOCKING:
- packages/contracts/src/contracts/bar_store/messages.py:61-66 - `StatusDay` has no calendar row field, so the status report cannot name the calendar file and row key for a `calendar_mismatch` bar as plan.md:85 and AC13 require; only `WriteResult.calendar_mismatch` carries it.
- packages/contracts/src/contracts/bar_files/manifest.py:79-84 - `_check_path` validates with `PurePosixPath` only; the probe accepted `C:/evil.parquet` and `C:evil.parquet`, and `Path(data_dir) / "C:/evil.parquet"` discards the data folder on Windows, so paths outside the data folder are not rejected.
MINOR:
- packages/contracts/tests/bar_store/test_messages.py:37-46 - the 3,000-bar test reuses the fixture's short connection name "provider" instead of the long connection names the task asks for; a manual run with a 200-char name still fits in 516,706 bytes, so the size holds but the test does not prove that case.
- packages/contracts/src/contracts/bar_files/schemas.py and packages/contracts/tests/bar_files/test_schemas.py:21-28 - zstd is neither declared nor tested; a pyarrow schema cannot carry a codec and the test writes with the default one, so nothing in `contracts` enforces the constitution's zstd rule.
- packages/contracts/tests/bar_store/test_messages.py:62-66 - version rejection is tested on encode only; `decode_message` rejects v2 with `UnknownStoreVersionError` (verified by probe) but has no test.
- packages/contracts/src/contracts/bar_files/manifest.py:51-54 - malformed manifest JSON or an unknown table key raises `msgspec.ValidationError`, not `ManifestError`; a caller catching `ManifestError` misses it.
SUGGEST:
- Add a `write_parquet(table, path, compression="zstd")` helper in `bar_files` plus a test that reads the Parquet metadata and asserts zstd, so the compression rule has one owner before the storage engine lands.
