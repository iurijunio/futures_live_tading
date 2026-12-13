# Task: initial load

## Goal
Implement `LoadPlanner` and the initial load loop that drives `DayBackfill`, covering AC1 to AC4 of
`docs/features/005-history-backfill/spec.md` ("Initial load"); see `plan.md` Run 2.

## Files
- `services/history_backfill/src/history_backfill/load/`.
- Config: earliest date per symbol in `history_backfill.toml` and `config.py`, if task 002 did not
  add it.
- Tests under `services/history_backfill/tests/load/`.

## Limits
- Contracts come only from `domain.expiry.generate_contracts` and the registry; no instrument symbol
  in code.
- What to fetch comes only from `bar_store.status`; no state file of the service.
- Do not change `day/` except to fix a defect, and say so.

## Done when
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass.
- Tests cover: two contracts loaded newest contract first and newest day first; empty days between
  days with bars do not stop the walk back; a contract with every day `final_no_data` stops older
  contracts of that symbol; the earliest date stops the walk; final, `closed`, `not_listed`,
  `expired` and `in_progress` days skipped; a restart halfway fetches only days not final, with a
  status reply paged past the size limit.
