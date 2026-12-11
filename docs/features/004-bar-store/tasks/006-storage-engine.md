# Task: storage engine

## Goal
`services/bar_store` gets its storage layer: single-instance lock, manifest generations, atomic
commit, rollback on start, retention and migrations, covering AC6, AC7, AC8 and AC10 of
`docs/features/004-bar-store/spec.md`.

## Files
- `services/bar_store/pyproject.toml` - new service; `pyarrow`, `duckdb`, `filelock` pinned.
- Root `pyproject.toml` - workspace member and test path.
- `services/bar_store/src/bar_store/storage/` - lock (`filelock`), generation writer (new files per
  generation, whole symbol-year files, year of the trading day), manifest switch with retry,
  rollback of uncommitted files on start, retention of 3 generations with deferred deletes,
  migrations (`0001_initial`, version in the manifest).
- `services/bar_store/src/bar_store/config.py`, `services/bar_store/bar_store.toml`,
  `logging.py` (JSON lines on stdout).
- Tests mirroring the folders.

## Limits
- No NATS and no batch rules here; task 007 adds them.
- No OS-specific code. Readers use only the `contracts.bar_files` helper.

## Done when
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass.
- Tests cover: a commit spanning two year files; a crash hook before the manifest switch then a
  restart that removes the uncommitted files; a DuckDB reader holding the old generation during a
  commit sees only old data and a new read sees only new data, with the old file's delete deferred
  (runs on Windows and Linux CI); a second instance refused; a killed instance's lock not blocking a
  new start; a session opening 31 December stored in the next year's file; log lines parse as JSON.
