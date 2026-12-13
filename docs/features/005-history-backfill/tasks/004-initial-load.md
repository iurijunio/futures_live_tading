# Task: initial load

## Goal
Implement `LoadPlanner` and the initial load loop that drives `DayBackfill`, covering AC1 to AC4 of
`docs/features/005-history-backfill/spec.md` ("Initial load"); see `plan.md` Run 2.

Also close the review leftovers of task 003 (`day/backfill.py` and its tests):
- A failed alert publish must not escape `DayBackfill.run`: wrap `AlertPublisher.send` so the
  `StoreError` still becomes a `DayResult` and the load goes on with the next day.
- Check the holiday calendar (`holidays.day_kind(trade_date)`) before the fetch, so a holiday-closed
  day returns `no_session` without a bridge call or a write.
- Rename the `day_not_final` log event (for example `day_skipped`); that name belongs to the alert
  kind of AC15.
- Import the schema version from `contracts.bar_store` instead of a local `SCHEMA_VERSION = 1`.
- One public datetime-to-nanoseconds helper in `packages/domain/src/domain/bars.py` (using
  `NS_PER_MICROSECOND`); `day/backfill.py`, `domain/batch_checks/checks.py`,
  `bar_store/status_report/reader.py` and `tests/backfill_support.py` use it.
- `test_gaps_are_marked_final_after_the_tries` also asserts the written bars are the gap-free subset
  (`len(write.bars) == count - 10`) and the full session range was requested.
- A test for a day with no session (empty `expected_minutes` and a holiday): no bridge request.

## Files
- `services/history_backfill/src/history_backfill/load/`.
- Config: earliest date per symbol in `history_backfill.toml` and `config.py`, if task 002 did not
  add it.
- Tests under `services/history_backfill/tests/load/`.
- For the leftovers: `day/`, `tests/day/`, `tests/backfill_support.py`, `domain/bars.py`,
  `domain/batch_checks/checks.py`, `bar_store/status_report/reader.py`.

## Limits
- Contracts come only from `domain.expiry.generate_contracts` and the registry; no instrument symbol
  in code.
- What to fetch comes only from `bar_store.status`; no state file of the service.
- Do not change `day/` except for the leftovers above or to fix a defect, and say so.

## Done when
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass.
- Tests cover: two contracts loaded newest contract first and newest day first; empty days between
  days with bars do not stop the walk back; a contract with every day `final_no_data` stops older
  contracts of that symbol; the earliest date stops the walk; final, `closed`, `not_listed`,
  `expired` and `in_progress` days skipped; a restart halfway fetches only days not final, with a
  status reply paged past the size limit.
- Each leftover of task 003 above is done, with the tests it names; a failed alert publish in
  `DayBackfill.run` has a test.
