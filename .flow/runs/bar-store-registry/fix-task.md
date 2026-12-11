# Fix: bar-store-registry review

## Goal
Fix the blocking item and the two suggestions of `.flow/runs/bar-store-registry/review-report.md`.

1. Add real-data tests in `packages/contracts/tests/reference/` that load `config/market/` with
   `load_reference` (as `test_real_holidays.py` does) and assert: MNQ tick 0.25, point value 2;
   MES tick 0.25, point value 5; MGC tick 0.10, point value 10; each symbol's calendar group; unknown
   symbol raises the typed error.
2. The symbol scan also covers `scripts/` and `packages/bridge_client/src`, and fails if a scan root
   other than `services/` is missing. `scripts/check_bridge.py` must not default `--symbol` to a
   symbol: make the argument required (or read the default from the registry).
3. The bridge client's market data folder can be overridden by `ClientConfig` (default stays the
   repo's `config/market/`), so the registry loads outside an editable checkout.

## Files
The test files above, `packages/contracts/tests/reference/test_no_instrument_symbols.py`,
`scripts/check_bridge.py` and its tests, `packages/bridge_client/src/bridge_client/config.py` and its
tests.

## Limits
- Same limits as `docs/features/004-bar-store/tasks/002-registry-migration.md`.

## Done when
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass.
