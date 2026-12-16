> **Removed by the owner on 2026-12-14.** The manual command is out of scope: a failed day is fetched again
> by the next start or daily update, and nothing else replaces it. Kept as a record of the decision only.

# Task: manual range command

## Goal
Add `python -m history_backfill.command --symbol --expiry --from --to [--force]`, which runs
`DayBackfill` for each trading day of the range, covering AC13 of
`docs/features/005-history-backfill/spec.md` ("Manual command"); see `plan.md` Run 3.

Also close the review leftovers of the task 005 bugfix (spec "Failures", AC10):
- `services/history_backfill/src/history_backfill/main.py:192` - when several groups share a due time
  and a dependency is down, the remaining tied dues retry it and send more alerts; stop the
  `for due in dues` loop after the first failed due (the next scheduled due picks them up).
- `services/history_backfill/tests/test_main.py:236` and `:268` - assert the whole `sleep.calls`
  sequence (or that no other sleep occurs between the failed run and the next due), not only the last
  call with `abs=2.0`.
- Move `DEPENDENCY_ERRORS` from `store/errors.py` to `history_backfill/dependencies.py` and import it
  from there in `main.py` and `schedule/runs.py`.
- `schedule/runs.py:27` - make the `swallow:` reason true for every caller: the alert log line was
  already written, and an alert outage must not replace the failure that caused it.

## Files
- `services/history_backfill/src/history_backfill/command.py`.
- `services/history_backfill/README.md` - command usage.
- Tests under `services/history_backfill/tests/test_command.py`.
- For the leftovers: `main.py`, `schedule/runs.py`, `store/errors.py`, `store/__init__.py`, the new
  `dependencies.py`, `tests/test_main.py` and a test for tied dues with a dependency down.

## Limits
- Reuse `DayBackfill` and the config loading; no second copy of the write or final rules.
- An unknown symbol, an expiry the registry does not generate or a reversed range exits with an
  error naming the argument.

## Done when
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass.
- Tests cover: a range written and marked with the same rules as the service; `--force` sending
  `force` on every batch; invalid symbol, expiry and range rejected; exit code 0 on success and
  non-zero when any day ended with a store error.
- Each leftover above is done; a test with two groups tied at one due and the bridge down sees exactly
  one alert and no retry before the next due.
- Under `SUGGEST:`, the exact commands the owner runs for AC18 (store, service, `check_bridge.py`
  kept connected) and what to copy into `docs/features/005-history-backfill/evidence.md`.
