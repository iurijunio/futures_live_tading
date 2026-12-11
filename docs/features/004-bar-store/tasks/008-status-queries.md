# Task: last ts and status report on NATS

## Goal
The service answers `bar_store.last_ts` and `bar_store.status`, covering AC20-AC25 of
`docs/features/004-bar-store/spec.md`.

## Files
- `services/bar_store/src/bar_store/status_report/` - reads bars, fetch records, final marks and
  known gaps through the manifest and calls `domain.bar_status`.
- `services/bar_store/src/bar_store/bus/` - the two handlers.
- `services/bar_store/README.md` - how to run the service, its config and its subjects.
- Tests mirroring the folders.

## Limits
- Status rules live in `domain.bar_status`; do not reimplement them.
- No change to message formats from task 005; report a problem instead.

## Done when
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass on Windows and Linux.
- Tests on the fake bus cover: last `ts` for a stored contract and none for an empty one; a report
  with every day status and kind; `market_wide_gap` across MNQ-like and MES-like test symbols; a
  final day with known gaps, then a fill recorded with its time; an undeclared year and an unchecked
  expiry giving `unknown_calendar` and `unverified_calendar` with no holes.
