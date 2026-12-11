VERDICT: pass

EVIDENCE: from repo root, uv at `%APPDATA%/Python/Python313/Scripts/uv.exe`:
- `uv run pytest -q` -> `247 passed in 10.36s` (final run; 5 of 6 full runs green, see MINOR 5)
- `uv run ruff check .` -> `All checks passed!`
- `uv run ruff format --check .` -> `231 files already formatted`
- `node .flow/lib/cli.mjs check` -> `check ok`
- crash repro (`<temp>/flow-bar-store-engine/repro_crash.py`): child killed with `os._exit(9)` inside the crash hook after the snapshot and before the manifest replace; exit code 9, leftovers `bars-000000000003.parquet` + snapshot 3, on-disk manifest stayed generation 2, old price 200 readable before and after restart; restart deleted the leftover parquet, the uncommitted snapshot and an injected orphan `symbol=TEST/year=2030/*.parquet`, left `<temp>/flow-bar-store-engine/outside.parquet` untouched, read 200, then recommit -> 300.
- reader repro (`<temp>/flow-bar-store-engine/repro_concurrency.py`): real OS handle `old_path.open("rb")` on the old generation while committing with `keep_generations=1`; commit succeeded, old path still present in `store.deleter.pending`, old DuckDB read 200, new read 300; after closing the handle the next commit removed the file.
- killed-lock repro (`repro_killed_who.py`): after `kill()` + `wait()`, a separate process acquires the lock immediately, the parent does too after 0.5 s; `repro_killed_latency.py` measured the OS release lag at 0-6 ms (see MINOR 1).
- version repro (`repro_killed_latency.py`): manifest on disk with `storage_version: 99` -> `ManifestError: unsupported storage version: 99`, lock released afterwards.
- tmp repro (`repro_tmp_leak.py`): `manifest.json.999.tmp` survives restart (MINOR 2); outside file survives.

BLOCKING:
- none

MINOR:
- `services/bar_store/src/bar_store/storage/instance_lock.py:23` - `acquire(timeout=0.0)` has no retry, and Windows keeps the killed process's byte-range lock for a few ms after exit. `repro_killed_race.py` (real subprocess, immediate restart) was refused by `InstanceLockedError` in 8/10 rounds; `repro_killed_latency.py` showed the lock free after 0 ms once and 6 ms in 7/8 rounds. The lock is not left behind permanently (AC8 intent holds, and the committed multiprocessing test passes), but an immediate supervisor restart can be refused. A short `timeout` or retry loop in `start()` would close it.
- `services/bar_store/src/bar_store/storage/manifest_io.py:59` - a crash between writing the temp file and `temp.replace(target)` leaves `manifest.json.<pid>.tmp` forever: `repro_tmp_leak.py` printed `temp file survives restart: True`. No reader impact (the manifest is unchanged), but AC6's "next start removes uncommitted files" does not cover these leftovers and they accumulate.
- `services/bar_store/src/bar_store/storage/migrations.py:22` - the `StorageMigrationError` branch is unreachable for an on-disk manifest: `contracts.bar_files` rejects `storage_version != 1` first, so the service raises `ManifestError` (a `ValueError`) instead of `StorageMigrationError`. `test_migrations.py:28` calls `apply_migrations` directly with a fabricated manifest, so the disk path is untested. Version 99 is still refused with a clear message and the lock is released (verified).
- `services/bar_store/tests/storage/test_store.py:53` - the AC7 test does not hold a real reader: DuckDB `execute` materializes the result and `delete_file` is a fake that raises `PermissionError`. The behavior is correct when a real OS handle is held (see EVIDENCE reader repro), but CI does not exercise it.
- `packages/bridge_client/tests/test_client_connection.py:101` - pre-existing flake unrelated to this change: `test_echoed_heartbeats_keep_the_connection_open` failed 1 of 6 full runs (`assert 1 >= 2`), passed 6/6 in isolation and 5/6 in the suite; makes `flow check` intermittently red.

SUGGEST:
- Remove empty `symbol=<S>/year=<YYYY>` directories once their last parquet is deleted (`repro_tmp_leak.py`: `year=2030` directory survives), so a directory scan does not show phantom years.
