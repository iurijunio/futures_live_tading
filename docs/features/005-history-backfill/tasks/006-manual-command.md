# Task: manual range command

## Goal
Add `python -m history_backfill.command --symbol --expiry --from --to [--force]`, which runs
`DayBackfill` for each trading day of the range, covering AC13 of
`docs/features/005-history-backfill/spec.md` ("Manual command"); see `plan.md` Run 3.

## Files
- `services/history_backfill/src/history_backfill/command.py`.
- `services/history_backfill/README.md` - command usage.
- Tests under `services/history_backfill/tests/test_command.py`.

## Limits
- Reuse `DayBackfill` and the config loading; no second copy of the write or final rules.
- An unknown symbol, an expiry the registry does not generate or a reversed range exits with an
  error naming the argument.

## Done when
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass.
- Tests cover: a range written and marked with the same rules as the service; `--force` sending
  `force` on every batch; invalid symbol, expiry and range rejected; exit code 0 on success and
  non-zero when any day ended with a store error.
- Under `SUGGEST:`, the exact commands the owner runs for AC18 (store, service, `check_bridge.py`
  kept connected) and what to copy into `docs/features/005-history-backfill/evidence.md`.
