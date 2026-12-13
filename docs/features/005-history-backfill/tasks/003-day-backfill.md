# Task: one contract, one day

## Goal
Implement `DayBackfill.run(contract, trade_date, force=False)`: fetch, write in batches with a
`FetchRecord`, apply the final rules and the store error and guard handling, covering AC8, AC9, AC11
and AC12 of `docs/features/005-history-backfill/spec.md` ("Marking final", "Failures",
"Final-day guard"); see `plan.md` Run 2.

Also close two leftovers of task 007:
- `packages/service_kit/tests/test_one_definition.py` also catches an annotated module-level
  assignment (`NS_PER_MINUTE: int = ...`); add a case for it.
- `packages/service_kit/tests/test_logging.py` imports without the `kit_logging` alias (code
  standard: no short import aliases).

## Files
- `services/history_backfill/src/history_backfill/day/`.
- Tests under `services/history_backfill/tests/day/`.
- The two `packages/service_kit/tests/` files above.

## Limits
- Use the `store/` and `fetch/` modules from task 002; change them only to fix a defect, and say so.
- Never send `force` unless the caller passed it.
- Never mark final a day whose session has not closed at the injected time, or after a disconnected
  or incomplete fetch.

## Done when
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass.
- Tests cover: a full day written and marked final; a day with missing minutes marked final after
  the tries; an empty day marked final after the tries; a disconnected or incomplete fetch written
  but not marked final; a day still open not marked final; batches never above 3,000 bars, each with
  its fetch record and `caller = "history_backfill"`; `final_day_guard` logged and alerted with no
  `force` sent; another `StoreError` logged with contract, day and code and a `store_error` alert;
  `force=True` passed through.
