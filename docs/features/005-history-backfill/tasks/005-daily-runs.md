> **Changed by the owner on 2026-12-14.** One daily download per closed session, after `schedule.update_delay_hours`;
> the after-close and second runs are removed, and so is `force` (the manual command is gone).

# Task: daily runs and service loop

## Goal
Implement `DailyPlanner` and `main.py`: initial load, then one daily run per
calendar group, with the alerts and failure behavior of the spec, covering AC5 to AC7, AC10 and AC15
of `docs/features/005-history-backfill/spec.md` ("Daily routine", "Failures", "Alerts"); see
`plan.md` Run 3.

Also close one review leftover of the task 004 bugfix:
- `services/bar_store/src/bar_store/batch_write/state.py:278` converts a datetime to nanoseconds by
  hand with a hard-coded `1_000`; use `domain.bars.to_ns` (no behavior change).

## Files
- `services/history_backfill/src/history_backfill/schedule/`, `main.py`.
- `services/history_backfill/README.md` - how to run, config keys, env var.
- Tests under `services/history_backfill/tests/schedule/` and `tests/test_main.py`.
- For the leftover: `services/bar_store/src/bar_store/batch_write/state.py`.

## Limits
- Due times come from `session_close` and each group's schedule plus the configured delays; no time
  of day and no instrument in code.
- The loop never exits on a bridge or NATS failure; only a config or registry error at start exits
  with an error.
- Do not change `day/` or `load/` except to fix a defect, and say so.

## Done when
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass.
- Tests with a stepped fake clock cover: after-close run at close plus delay for each group, only
  for contracts alive that day, marking final; second run at close plus second delay correcting a
  changed bar and marking final again; a day before its close never marked final; `day_not_final`
  alert after the second run; bridge and NATS unreachable logged and alerted, the loop still running
  and the next run fetching the same days; two groups with different close times.
- `bar_store/batch_write/state.py` uses `domain.bars.to_ns`; the existing `bar_store` tests still pass.
