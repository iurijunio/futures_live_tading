# Fix: bar-store-engine review minors

## Goal
The review passed; fix its first four minor items and the suggestion from
`.flow/runs/bar-store-engine/review-report.md` (repro scripts are in the run's temp folder). Leave
the bridge_client heartbeat flake alone; it has its own run.

1. Instance lock: `start()` retries for a short configurable time (default 2 s, in `bar_store.toml`)
   before raising `InstanceLockedError`, so an immediate restart after a kill succeeds.
   `repro_killed_race.py` must succeed 10/10.
2. Start-up rollback also removes leftover `manifest.json.*.tmp` files in the data folder.
3. A manifest with an unknown `storage_version` read from disk raises `StorageMigrationError` with
   a clear message (wrap the contracts error); test it through a file on disk.
4. The AC7 test holds a real open handle on the old generation's file (open the file, or a DuckDB
   reader that keeps it open) instead of a fake `delete_file`, on Windows and Linux; the delete is
   deferred while held and done after release.
5. Remove an empty `symbol=<S>/year=<YYYY>` folder once its last file is deleted, only inside the
   data folder.

## Files
`services/bar_store/` only.

## Limits
- Same limits as `docs/features/004-bar-store/tasks/006-storage-engine.md`.

## Done when
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass.
- `repro_killed_race.py` and `repro_tmp_leak.py` give the fixed results (report their output).
