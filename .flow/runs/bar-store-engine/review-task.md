# Review: bar-store-engine (task 006-storage-engine)

Review the uncommitted changes in this checkout (`git diff` plus untracked files) against the task
`docs/features/004-bar-store/tasks/006-storage-engine.md`, the "Storage" section of
`docs/features/004-bar-store/spec.md` (AC6, AC7, AC8, AC10), the plan and `docs/constitution.md`.
Ignore the untracked `.flow/` files. Report blocking and minor problems separately, with evidence
from commands you ran; write repro scripts in the run's temp folder for crash and concurrency cases.

Check in particular:
- Atomic commit: new files per generation, manifest switched by an atomic replace (with retry on
  Windows sharing errors), never an in-place rewrite; a crash at any point leaves the previous
  generation readable and the next start removes uncommitted files.
- Year file chosen by the trading day (session opening 31 December goes to the next year), from the
  calendar data, with no symbol in code.
- Retention keeps exactly 3 generations; a file still open by a reader is not deleted and its delete
  is retried later; nothing outside the data folder is ever deleted.
- Single-instance lock with `filelock`: a second instance is refused with a clear error; a killed
  process does not block a new start (test it with a real subprocess, not only in-process).
- Migrations: `0001_initial`, version in the manifest, a newer unknown version refused.
- Files written only through the `contracts.bar_files` zstd writer and schemas; readers only through
  the contracts helper.
- Logging is JSON lines on stdout; config from `bar_store.toml`, no hardcoded paths.
- Dependencies pinned; no NATS and no batch rules; no OS-specific branches; `.flow/code-standards.md`.

Run: `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` (uv may be at
`%APPDATA%/Python/Python313/Scripts/uv.exe`).
